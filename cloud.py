"""Feishu publication. Never follow arbitrary paths embedded in Markdown."""
from datetime import date
import hashlib
import json
import os
import re
from threading import Lock
from urllib.parse import urlsplit, parse_qs

from dotenv import dotenv_values
from flask import Blueprint, abort, jsonify, request

from aslite import db
import vault
from reading import image_path, store_image
from vendor.md2feishu2md.feishu2md import render_document
from vendor.md2feishu2md.feishu_api import API, BATCH, FeishuClient, FeishuError, get_credentials
from vendor.md2feishu2md.md2feishu import parse_md_text, item_to_child

cloud = Blueprint('cloud', __name__)
locks = [Lock() for _ in range(32)]
PRIVATE = '<!-- private -->'
config_lock = Lock()
creation_lock = Lock()
TOKEN = re.compile(r'^[a-zA-Z0-9_-]{1,180}$')


def credentials():
    saved = vault.read('feishu')
    if saved:
        return tuple(json.loads(saved))
    file = dotenv_values(db.ROOT / '.env', interpolate=False, encoding='utf-8-sig')
    app = os.getenv('FEISHU_APP_ID') or file.get('FEISHU_APP_ID')
    secret = os.getenv('FEISHU_APP_SECRET') or file.get('FEISHU_APP_SECRET')
    if app and secret:
        return app, secret
    path = os.getenv('FEISHU_CONFIG_PATH') or file.get('FEISHU_CONFIG_PATH')
    if path:
        try:
            return get_credentials(path)
        except FeishuError:
            pass
    return None


class Client(FeishuClient):
    def call(self, method, path, **options):
        return self._json(self._request(method, API + path, **options))['data']

    def create(self, title, target):
        if target['type'] == 'wiki':
            body = dict(obj_type='docx', node_type='origin', title=title)
            if target['token']:
                body['parent_node_token'] = target['token']
            node = self.call('POST', f"/wiki/v2/spaces/{target['space']}/nodes", json=body)['node']
            return node['obj_token'], 'https://feishu.cn/wiki/' + node['node_token']
        doc = self.call('POST', '/docx/v1/documents',
                        json=dict(title=title, folder_token=target['token']))['document']['document_id']
        return doc, 'https://feishu.cn/docx/' + doc

    def upload(self, doc, block, file):
        params = dict(file_name=file.name, parent_type='docx_image', parent_node=block,
                      size=str(file.stat().st_size))
        with file.open('rb') as stream:
            result = self.call('POST', '/drive/v1/medias/upload_all',
                               data=params, files={'file':(file.name,stream)})
        self._batch_update(doc, [dict(block_id=block, replace_image=dict(token=result['file_token']))])

    def revision(self, doc):
        return self.call('GET',f'/docx/v1/documents/{doc}')['document']['revision_id']

    def delete_range(self, doc, start, end, revision):
        path = f'/docx/v1/documents/{doc}/blocks/{doc}/children/batch_delete'
        self.call('DELETE',path,params={'document_revision_id':revision},
                  json={'start_index':start,'end_index':end})

    def download(self, token):
        if not TOKEN.fullmatch(token):
            abort(400, '无效的图片标识')
        return self._request('GET',f'{API}/drive/v1/medias/{token}/download').content


def check_pair(data):
    app, secret = data.get('app'), data.get('secret')
    if not all(isinstance(t,str) and TOKEN.fullmatch(t) for t in (app,secret)):
        abort(400, '请填写有效的 App ID 和 App Secret')
    return app,secret


@cloud.post('/api/feishu/test')
def test_access():
    data = request.json
    client = Client(*check_pair(data)) if data.get('app') or data.get('secret') else connect()
    spaces = client.list_wiki_spaces()
    return jsonify(ok=True,spaces=len(spaces))


@cloud.post('/api/feishu/config')
def save_config():
    with config_lock:
        if request.json.get('removeSaved') is True:
            vault.write('feishu','')
            return jsonify(ok=True)
        app,secret = check_pair(request.json)
        if request.json.get('remember') is True:
            vault.write('feishu',json.dumps([app,secret]))
            return jsonify(ok=True)
        if credentials():
            abort(409, '已有凭据，如需更改请编辑本机 .env')
        file = db.ROOT / '.env'
        previous = file.read_text('utf-8-sig') if file.exists() else ''
        with db.open_atomic(file, 'w', encoding='utf-8') as stream:
            stream.write(previous.rstrip('\n') + f"\nFEISHU_APP_ID={app}\nFEISHU_APP_SECRET={secret}\n")
    return jsonify(ok=True)


def connect():
    pair = credentials()
    if not pair:
        abort(400, '请在 .env 中配置飞书应用或 FEISHU_CONFIG_PATH')
    return Client(*pair)


@cloud.errorhandler(FeishuError)
def failure(exc):
    # API responses may echo user content or parameters.
    code = str(exc.code) if TOKEN.fullmatch(str(exc.code)) else '未知'
    return jsonify(error=f'飞书请求失败（{code}），请检查授权与目录权限，刷新确认云端状态'), 502


def binding(pid):
    with db.database() as conn:
        row = conn.execute('SELECT state FROM cloud_docs WHERE paper=?', (pid,)).fetchone()
    return json.loads(row[0]) if row else {}


def remember(pid, state):
    with db.database() as conn:
        conn.execute('INSERT OR REPLACE INTO cloud_docs VALUES(?,?)', (pid,json.dumps(state)))


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def public_note(p):
    text = p['note'].partition(PRIVATE)[0].strip()
    text = re.sub(r'\[([^\]]+)\]\((?:https?://(?:localhost|127\.0\.0\.1)(?::\d+)?)?/reader/[^)]*\)',r'\1',text)
    return re.sub(r'\]\(<(https?://[^\s<>]+)>\)',r'](\1)',text)


def prepare(pid, text):
    if not text:
        abort(400, '公开部分为空，请先写笔记')
    if re.search(r'(?:file://|https?://(?:localhost|127\.0\.0\.1)|[A-Za-z]:\\)',text,re.I):
        abort(400, '笔记中有本机路径，请移除后再发布')
    items = parse_md_text(text)
    if not items:
        abort(400, '没有可发布的内容')
    for item in items:
        if item['kind'] == 'image':
            name = re.fullmatch(fr'/api/papers/{pid}/images/([0-9a-f]{{64}}\.png)',item['src'])
            if not name or not image_path(pid,name[1]).is_file():
                abort(400, '仅能上传本篇笔记中粘贴的图片和 PDF 截图')
        elif item['kind'] != 'code' and '![' in item.get('text',''):
            abort(400, '请将图片单独放在一行')
    return items


def write_items(client, doc, pid, items, index):
    ids = []
    pos = 0
    while pos < len(items):
        if items[pos]['kind'] == 'table':
            ids.append(client.create_table(doc,items[pos],index=index+pos))
            pos += 1
            continue
        batch = []
        start = pos
        while pos < len(items) and items[pos]['kind'] != 'table' and len(batch) < BATCH:
            batch.append(item_to_child(items[pos]))
            pos += 1
        created = client.add_children(doc,batch,index=index+start)
        if len(created) != len(batch):
            abort(502, '飞书写入不完整，请检查文档')
        for item,block in zip(items[start:pos],created):
            bid = block['block_id']
            ids.append(bid)
            if item['kind'] == 'image':
                client.upload(doc,bid,image_path(pid,item['src'].split('/')[-1]))
    return ids


def target_of(data):
    kind, token, space = (data.get(k,'') for k in ('type','token','space'))
    if kind not in ('wiki','folder') or any(not isinstance(t,str) or t and not TOKEN.fullmatch(t)
                                           for t in (space,token)):
        abort(400, '目标目录无效')
    return dict(type=kind, token=token, space=space)


@cloud.post('/api/feishu/targets')
def targets():
    target = target_of(request.json)
    client = connect()
    token,space = target['token'],target['space']
    if target['type'] == 'folder':
        rows = [dict(name=f['name'],type='folder',token=f['token']) for f in client.list_folder_children(token)
                if f['type']=='folder']
    elif not space:
        rows = [dict(name=f['name'],type='wiki',space=str(f['space_id']),token='')
                for f in client.list_wiki_spaces()]
    else:
        rows = [dict(name=f['title'],type='wiki',space=space,token=f['node_token'])
                for f in client.list_wiki_nodes(space,token or None)]
    return jsonify(items=rows)


def snapshot(client, state):
    revision = client.revision(state['doc'])
    blocks = client.read_blocks(state['doc'])
    if revision != client.revision(state['doc']):
        abort(409, '读取时文档仍在编辑，请稍后再试')
    by_id = {b['block_id']:b for b in blocks}
    children = by_id.get(state['doc'],{}).get('children',[])
    if state.get('start') not in children or state.get('end') not in children:
        abort(409, '文档同步边界缺失，为保护内容已停止更新')
    start,end = children.index(state['start'])+1,children.index(state['end'])
    if end < start:
        abort(409, '文档同步边界顺序有误')
    ids = children[start:end]

    def tree(bid):
        block = by_id.get(bid)
        if not block:
            abort(409, '文档读取不完整，请重试')
        children = block.get('children') or (block.get('table') or {}).get('cells') or []
        return [block, [tree(child) for child in children]]
    trees = [digest(tree(i)) for i in ids]
    return dict(start=start, ids=ids, blocks=blocks, remote=digest(trees), trees=trees,
                revision=revision)


def finish(pid,state,view,items,text):
    state.update(remote=view['remote'], local=digest(text), items=[digest(it) for it in items])
    remember(pid,state)


def replace_changed(client, pid, state, view, items):
    """Insert first, re-read and compare old trees before revision-guarded deletion."""
    previous = state.get('items') or []
    ids = view['ids']
    new = [digest(it) for it in items]
    left = right = 0
    if len(previous) == len(ids):
        limit = min(len(new),len(ids))
        while left < limit and previous[left] == new[left]:
            left += 1
        while right < limit-left and previous[-1-right] == new[-1-right]:
            right += 1
    old_end = len(ids)-right
    if left == old_end and left == len(new)-right:
        return view
    doc = state['doc']
    added = write_items(client,doc,pid,items[left:len(new)-right],view['start']+left)
    staged = snapshot(client,state)
    stop = left+len(added)
    if (staged['ids'] != ids[:left]+added+ids[left:] or
            staged['trees'][:left]+staged['trees'][stop:] != view['trees']):
        abort(409, '更新时云端有改动，保留原块和新增内容，请先核对')
    if old_end > left:
        first = staged['start']+stop
        client.delete_range(doc,first,first+old_end-left,staged['revision'])
    final = snapshot(client,state)
    if final['trees'] != staged['trees'][:stop]+view['trees'][old_end:]:
        abort(409, '更新后云端有改动，请重新核对')
    return final


def to_markdown(client,pid,blocks):
    body,images = render_document(blocks)
    for item in images:
        url = store_image(pid,client.download(item['file_token']))
        body = body.replace('](images/'+item['name']+')',']('+url+')')
    return body


def managed_markdown(client,pid,state,view):
    blocks = [dict(b,children=view['ids']) if b['block_id']==state['doc'] else b
              for b in view['blocks']]
    return to_markdown(client,pid,blocks)


@cloud.post('/api/papers/<int:pid>/import')
def import_doc(pid):
    load_paper(pid)
    match = re.fullmatch(r'https://(?:[\w-]+\.)?feishu\.cn/(wiki|docx)/([a-zA-Z0-9_-]+)(?:[?#].*)?',
                         str(request.json.get('url','')).strip())
    if not match:
        abort(400,'请粘贴飞书新版文档或知识库文档链接')
    client = connect()
    doc = match[2]
    if match[1]=='wiki':
        node = client.get_wiki_node(doc)
        if node.get('obj_type') != 'docx':
            abort(400,'仅支持新版云文档')
        doc = node['obj_token']
    return jsonify(text=to_markdown(client,pid,client.read_blocks(doc)))


@cloud.post('/api/papers/<int:pid>/reconcile')
def reconcile(pid):
    request.max_content_length = 2 * 1024 * 1024
    with locks[pid % len(locks)]:
        p = load_paper(pid)
        state = binding(pid)
        if not state:
            abort(409,'请先发布文档')
        data = request.json
        action = data.get('action')
        if action=='unlink':
            if data.get('url') != state['url']:
                abort(409,'文档关联已变更')
            with db.database() as conn:
                conn.execute('DELETE FROM cloud_docs WHERE paper=?',(pid,))
            return jsonify(info(p))
        client = connect()
        view = snapshot(client,state)
        text = public_note(p)
        stamp = digest([state['doc'],view['remote'],p['note']])
        remote_changed = state.get('remote') != view['remote']
        if action=='review':
            return jsonify(remote=managed_markdown(client,pid,state,view), stamp=stamp,
                           local=text, localChanged=state.get('local')!=digest(text),
                           remoteChanged=remote_changed)
        if data.get('stamp') != stamp:
            abort(409,'本地或云端在预览后发生修改，请重新比较')
        if action=='push':
            if remote_changed:
                abort(409,'云端有未合并的更改，禁止覆盖')
            items = prepare(pid,text)
            final = replace_changed(client,pid,state,view,items)
            finish(pid,state,final,items,text)
        elif action=='merge':
            merged = data.get('content')
            if not isinstance(merged,str) or PRIVATE in merged or not merged.strip():
                abort(400,'请核对合并的公开内容')
            remote = managed_markdown(client,pid,state,view)
            _,mark,private = p['note'].partition(PRIVATE)
            note = merged.rstrip() + ('\n\n'+mark+private if mark else '')
            if len(note)>100000:
                abort(400,'合并后笔记超过 100000 字')
            if client.revision(state['doc']) != view['revision']:
                abort(409,'云端已变更，请重新预览')
            # Merging acknowledges exactly the reviewed cloud snapshot. No cloud write.
            state.update(remote=view['remote'],local=digest(remote.strip()),items=[])
            with db.database() as conn:
                changed = conn.execute('UPDATE papers SET note=? WHERE id=? AND note=?',
                                       (note,pid,p['note']))
                if not changed.rowcount:
                    abort(409,'笔记已在其他窗口修改')
                db.note_edited(conn,pid)
                conn.execute('UPDATE cloud_docs SET state=? WHERE paper=?',(json.dumps(state),pid))
        else:
            abort(400,'无效的同步操作')
        return jsonify(info(load_paper(pid)))


def load_paper(pid):
    p = db.paper(pid)
    if not p:
        abort(404)
    return p


def info(p):
    state = binding(p['id'])
    text = public_note(p)
    return dict(ready=bool(credentials()), url=state.get('url'), content=text, stamp=digest(text),
                changed=state.get('local') != digest(text), complete='remote' in state,
                private=PRIVATE in p['note'], title=p['title'], today=date.today().isoformat(),
                source=next(iter(p['links'])))


def index_fields(p,state):
    return {'论文标题':p['title'], '原文':next(iter(p['links'])), '笔记链接':state['url'],
            '发布时间':p['date'], '机构':'、'.join(p['orgs']), '研究方向':'、'.join(p['topics']),
            '阅读状态':'已读' if p['read'] else '未读'}


def table_target(client,url,new):
    target = urlsplit(url)
    match = re.fullmatch(r'/(base|wiki)/([a-zA-Z0-9_-]+)/?',target.path)
    if (not match or target.scheme!='https' or
            not re.fullmatch(r'(?:[\w-]+\.)?feishu\.cn',target.netloc)):
        abort(400,'请粘贴飞书多维表格的 /base/ 或 /wiki/ 链接')
    app = match[2]
    if match[1]=='wiki':
        node = client.get_wiki_node(app)
        if node.get('obj_type')!='bitable':
            abort(400,'此链接未指向多维表格')
        app = node['obj_token']
    table = parse_qs(target.query).get('table',[''])[0]
    if not new and not TOKEN.fullmatch(table):
        abort(400,'请选择目标数据表，复制带 table 参数的链接')
    return app,table


@cloud.route('/api/papers/<int:pid>/index',methods=['GET','POST'])
def index_record(pid):
    with locks[pid % len(locks)]:
        p = load_paper(pid)
        state = binding(pid)
        if not state.get('remote'):
            abort(400,'请先完成飞书文档发布')
        fields = index_fields(p,state)
        target = db.setting('feishu_index','')
        if request.method=='GET':
            return jsonify(fields=fields, url=target, stamp=digest(fields))
        if request.json.get('stamp') != digest(fields):
            abort(409,'索引内容已变化，请重新预览')
        client = connect()
        new = request.json.get('create') is True
        app,table = table_target(client,str(request.json.get('url','')).strip(),new)
        root = f'/bitable/v1/apps/{app}/tables'
        if new:
            schema = [dict(field_name=name,type=1) for name in fields]
            table = client.call('POST',root,json={'table':{'name':'PaperRadar','fields':schema}})['table_id']
        url = f'https://feishu.cn/base/{app}?table={table}'
        endpoint = f'{root}/{table}/records'
        known = state.get('records',{}).get(digest(url))
        if not known:
            # Recover an existing binding after local data restore or a timed-out create.
            query = dict(conjunction='and',conditions=[
                dict(field_name='笔记链接',operator='is',value=[state['url']])])
            found = client.call('POST',endpoint+'/search',json={'filter':query})
            matches = found.get('items') or []
            if len(matches)>1 or found.get('has_more'):
                abort(409,'同一篇笔记存在多条记录，请先去重')
            known = matches[0]['record_id'] if matches else None
        result = client.call('PUT' if known else 'POST',endpoint+('/'+known if known else ''),
                             json={'fields':fields})
        state.setdefault('records',{})[digest(url)] = result['record']['record_id']
        remember(pid,state)
        db.set_value('feishu_index',url)
        return jsonify(url=url,updated=bool(known))


@cloud.get('/api/papers/<int:pid>/cloud')
def status(pid):
    return jsonify(info(load_paper(pid)))


@cloud.post('/api/papers/<int:pid>/publish')
def publish(pid):
    return jsonify(publish_note(pid, request.json))


def destination(data):
    target = target_of(data)
    if not (target['space'] if target['type']=='wiki' else target['token']):
        abort(400, '请指定知识库或文件夹')
    return target


def publish_note(pid, data):
    with locks[pid % len(locks)]:
        p = load_paper(pid)
        text = public_note(p)
        if digest(text) != data.get('stamp'):
            abort(409, '笔记与预览不一致，请重新预览')
        items = prepare(pid,text)
        if binding(pid):
            abort(409, '已绑定云文档，请重新打开飞书面板')
        target = destination(data)
        title = data.get('documentTitle', '')
        if not isinstance(title, str) or len(title)>240 or re.search(r'[\x00-\x1f]', title):
            abort(400, '文档名应为 240 字以内的单行文字')
        title = title.strip()
        client = connect()
        with creation_lock:
            if title:
                if target['type']=='wiki':
                    children = client.list_wiki_nodes(target['space'], target['token'] or None)
                    names = (item['title'] for item in children)
                else:
                    names = (item['name'] for item in client.list_folder_children(target['token']))
                if title in names:
                    abort(409, '目标位置已有同名文档，请核对后另取文档名')
            doc,url = client.create(title or p['title'][:240], target)
            state = dict(doc=doc,url=url,target=target,documentTitle=title or p['title'][:240])
            remember(pid,state)
        source = next(iter(p['links']))
        labels = [f"[论文原文]({source})", 'PaperRadar · 笔记开始', 'PaperRadar · 笔记结束（下方可自由编辑）']
        markers = client.add_children(doc,[item_to_child(dict(kind='text',text=t)) for t in labels])
        state.update(start=markers[1]['block_id'],end=markers[2]['block_id'])
        remember(pid,state)
        index = snapshot(client,state)['start']
        ids = write_items(client,doc,pid,items,index)
        view = snapshot(client,state)
        if view['ids'] != ids:
            abort(409, '发布期间云端有新改动，请检查文档')
        finish(pid,state,view,items,text)
        return info(p)
