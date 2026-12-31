"""Local relevance feedback. Only public paper metadata enters the content vectors."""
from collections import Counter, defaultdict
from datetime import datetime
from functools import lru_cache
import json
from math import exp, log, log1p, sqrt
import re
import time

from flask import Blueprint, abort, jsonify, request

from aslite import db
from discovery import PATTERNS
from search_sources import expand
from similarity import features, tokens, local_vectors

interests = Blueprint('interests',__name__)
DAY = 86400
MAX_ROWS = 1000
TITLES = dict(search='搜索',search_paper='搜索后选阅',keyword='主动关注',dwell='有效阅读',read='标为已读',highlight='高亮',
              prior='历史阅读',vote='感兴趣')
HALF_LIFE = dict(search=14,search_paper=120,dwell=45,read=45,highlight=60,prior=30,vote=90)
WEIGHTS = dict(search=1.0,search_paper=7.0,dwell=1.4,read=2.0,highlight=2.6,prior=1.1,vote=4.5)


def entities(paper):
    authors={part.strip().casefold():part.strip() for part in re.split(r'[,;]',paper.get('authors',''))
             if len(part.strip())>=3 and part.strip().casefold()!='et al.'}
    orgs={name.strip().casefold():name.strip() for name in paper.get('orgs',[]) if name.strip()}
    return authors,orgs


def alias_pattern(aliases):
    terms = [r'[\s-]+'.join(map(re.escape, re.split(r'[\s-]+', alias))) for alias in aliases]
    return re.compile(r'(?<!\w)(?:'+ '|'.join(terms)+r')(?!\w)',re.I)


def keyword_value(value,details):
    if not isinstance(value,str) or not 2<=len(value.strip())<=100:
        abort(400,'请输入 2 到 100 个字符的研究关键词')
    text=' '.join(value.split())
    if not re.search(r'\w',text) or re.search(r'://|@|(?:sk-|ghp_|github_pat_|bearer\s)|[a-z0-9_-]{35,}',text,re.I):
        abort(400,'请填写研究关键词')
    for keyword, detail in details.items():
        if alias_pattern([keyword,detail['label'],*detail['aliases']]).fullmatch(text):
            return keyword
    return expand(text).casefold()


def update_keywords(conn,action,value):
    conn.execute('BEGIN IMMEDIATE')
    details=conn.execute("SELECT value FROM settings WHERE key='interest_keyword_details'").fetchone()
    value=keyword_value(value,json.loads(details[0]) if details else {})
    row=conn.execute("SELECT value FROM settings WHERE key='interest_keywords'").fetchone()
    keywords=json.loads(row[0]) if row else []
    if action=='pin':
        if value in keywords:
            return
        if len(keywords)>=20:
            abort(400,'最多保存 20 个主动关注的关键词')
        keywords.append(value)
    elif value in keywords:
        keywords.remove(value)
    conn.execute("INSERT OR REPLACE INTO settings VALUES('interest_keywords',?)",(json.dumps(keywords),))


def record(conn,kind,sample,value=1):
    stamp=int(time.time())
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    if conn.execute("SELECT value FROM settings WHERE key='learn_interests'").fetchone()[0]!='1':
        return
    sample=str(sample)
    if kind in ('read','dwell','highlight'):
        conn.execute("DELETE FROM interest_signals WHERE kind='prior' AND sample=?",(sample,))
    if not value:
        conn.execute("DELETE FROM interest_signals WHERE kind=? AND sample=?",(kind,sample))
        return
    old=conn.execute('SELECT amount,touched FROM interest_signals WHERE kind=? AND sample=?',
                     (kind,sample)).fetchone()
    if old and kind in ('search','dwell'):
        if stamp-old['touched'] < (600 if kind=='search' else 10):
            return
        # Repeating a search or leaving a single document open has diminishing returns.
        value=min(value+old['amount'],10 if kind=='search' else 900)
    conn.execute("""INSERT INTO interest_signals(kind,sample,amount,touched) VALUES(?,?,?,?)
                 ON CONFLICT(kind,sample) DO UPDATE SET amount=excluded.amount,touched=excluded.touched""",
                 (kind,sample,value,stamp))
    conn.execute("""DELETE FROM interest_signals WHERE touched<? OR id IN
                 (SELECT id FROM interest_signals ORDER BY touched DESC,id DESC LIMIT -1 OFFSET ?)""",
                 (stamp-180*DAY,MAX_ROWS))


def remember_search(q):
    if not isinstance(q,str) or not 2<=len(q.strip())<=300:
        return
    # Keep a bounded term list. Do not retain URLs, credential-like strings or field expressions.
    if re.search(r'://|@|[/\\]|:|(?:sk-|ghp_|github_pat_|bearer\s)|[a-z0-9_-]{35,}',q,re.I):
        return
    words=list(dict.fromkeys(tokens(expand(q))))[:10]
    if words:
        with db.database() as conn:
            record(conn,'search',' '.join(words))


def normalize(mapping):
    length=sqrt(sum(n*n for n in mapping.values())) or 1
    return {k:v/length for k,v in mapping.items()}


@lru_cache(maxsize=1)
@local_vectors
def corpus(records,aliases=()):
    """Bound the cached vectors and reuse them across profile updates and pagination."""
    docs={}
    df=Counter()
    patterns=[(term,alias_pattern(names)) for term,names in aliases]
    for pid,title,abstract in records:
        abstract=abstract[:2200]
        counts=features(title,abstract)
        for term,pattern in patterns:
            if pattern.search(title):
                counts[term]=8
            elif pattern.search(abstract):
                counts[term]=3
        df.update(counts.keys())
        docs[pid]=counts
    idf={word:1+log((len(records)+1)/(1+n)) for word,n in df.items()}
    for pid,counts in docs.items():
        # Cap rare-word influence. Boost title phrases over isolated abstract words.
        weights=Counter({term:(1+log(n))*min(idf[term],5)*(1.4 if ' ' in term else 1)
                         for term,n in counts.items()})
        docs[pid]=normalize(dict(weights.most_common(60)))
    return docs


def signal_weight(row,now):
    kind=row['kind']
    if kind=='keyword':
        return 5.0
    strength=WEIGHTS[kind]
    if kind=='search':
        strength*=1+.45*log(row['amount'])
    elif kind=='dwell':
        strength*=min(2.6,log1p(row['amount']/30))
    age=max(0,now-row['touched'])/DAY
    return strength*2**(-age/HALF_LIFE[kind])


def strongest(values,limit=8):
    ranked=[]
    for term,n in Counter(values).most_common():
        if n<=0:
            break
        if any(term in other.split() for other,_ in ranked):
            continue
        ranked.append((term,n))
        if len(ranked)>=limit:
            break
    return ranked


class Profile:
    def __init__(self,library,inspect=False,team_lookup=None):
        self.team_lookup=team_lookup
        self.enabled=db.setting('learn_interests','1')=='1'
        self.strength=int(db.setting('interest_strength','40'))
        self.votes={}
        self.keywords=json.loads(db.setting('interest_keywords','[]'))
        details=json.loads(db.setting('interest_keyword_details','{}'))
        self.keyword_labels={term:details[term]['label'] for term in self.keywords if term in details}
        self.prefer_surveys=db.setting('interest_prefer_surveys','0')=='1'
        self.history=[]
        self.summary=Counter()
        self.topics=Counter()
        self.mass=0
        self.negative_mass=0
        self.positive={}
        self.negative={}
        self.vectors={}
        self.own=defaultdict(float)
        self.origin={}
        self.search_papers=[]
        self.search_ids=set()
        now=int(time.time())
        if not self.enabled and not inspect:
            return
        with db.database() as conn:
            rows=conn.execute('SELECT * FROM interest_signals WHERE touched>=? ORDER BY touched DESC,id DESC',
                              (now-180*DAY,)).fetchall()
        rows.extend(dict(kind='keyword',sample=word) for word in self.keywords)
        if not rows:
            return
        lookup={p['id']:p for p in library}
        aliases=tuple((term,(term,*details[term]['aliases'])) for term in self.keywords if term in details)
        self.vectors=corpus(tuple((p['id'],p['title'],p['summary']) for p in library),aliases)
        self.votes={int(r['sample']):r['amount'] for r in rows if r['kind']=='vote'}
        pos,neg=Counter(),Counter()
        sources=defaultdict(Counter)
        for row in rows:
            kind=row['kind']
            query=kind in ('search','keyword')
            pid=None if query else int(row['sample'])
            if not query and pid not in lookup:
                continue
            dislike=kind=='vote' and row['amount']<0
            title=row['sample'] if query else lookup[pid]['title']
            weight=signal_weight(row,now)
            label='少推荐' if dislike else TITLES[kind]
            muted=not dislike and self.votes.get(pid)==-1
            if inspect and kind!='keyword':
                self.summary[label]+=1
                self.history.append(dict(id=row['id'],label=label,title=title,amount=row['amount'],kind=kind,
                    muted=muted,date=datetime.fromtimestamp(row['touched']).strftime('%m-%d %H:%M')))
            if muted:
                continue
            if kind=='search_paper':
                self.search_ids.add(pid)
                if len(self.search_papers)<24:
                    teams=team_lookup(lookup[pid]) if team_lookup else {}
                    self.search_papers.append((lookup[pid],entities(lookup[pid]),teams,weight/WEIGHTS[kind]))
            if inspect:
                topics=([name for name,pattern in PATTERNS.items() if pattern.search(title)]
                        if query else lookup[pid]['topics'])
                if len(topics)>1 and '通用 AI' in topics:
                    topics=[name for name in topics if name!='通用 AI']
                for topic in topics:
                    self.topics[topic]+=weight*(-.6 if dislike else 1)/len(topics)
            if query:
                if kind=='keyword' and title in self.keyword_labels:
                    vector={title:1.0}
                else:
                    vector=normalize({k:1.5 if ' ' in k else 1 for k in features(title,'')})
            else:
                vector=self.vectors[pid]
            if not vector:
                continue
            if dislike:
                self.negative_mass+=weight
            else:
                self.mass+=weight
                if pid:
                    self.own[pid]+=weight
            for word,v in vector.items():
                if dislike:
                    neg[word]+=v*weight
                else:
                    pos[word]+=v*weight
                    sources[word][label]+=v*weight
        self.pos_length=sqrt(sum(n*n for n in pos.values())) or 1
        self.positive=normalize(pos)
        self.negative=normalize(neg)
        self.origin={w:counts.most_common(1)[0][0] for w,counts in sources.items()}

    def describe(self,limit):
        terms=strongest({k:v-.42*self.negative.get(k,0) for k,v in self.positive.items()},12)
        total=sum(n for n in self.topics.values() if n>0)
        topics=[dict(name=k,share=round(n/total*100)) for k,n in self.topics.most_common() if n>0]
        return dict(enabled=self.enabled,strength=self.strength,total=len(self.history),summary=self.summary,
                    preferSurveys=self.prefer_surveys,keywordLabels=self.keyword_labels,
                    recent=self.history[:limit],topics=topics,keywords=self.keywords,terms=[dict(term=k,share=round(n/terms[0][1]*100),
                    source=self.origin[k]) for k,n in terms])

    def apply(self,p):
        pick=p['pick']
        pid=p['id']
        pick['feedback']=self.votes.get(pid,0)
        if not self.enabled or not self.strength or not self.vectors:
            return
        vec=self.vectors[pid]
        self.apply_search_priority(p,vec)
        # Remove the candidate's own contribution so it cannot recommend itself.
        own=self.own.get(pid,0)/self.pos_length
        shared={w:v*(self.positive[w]-own*v) for w,v in vec.items() if w in self.positive}
        positive=max(0,sum(shared.values()))
        negative=sum(v*self.negative.get(w,0) for w,v in vec.items())
        base=pick['score']
        if base is None:
            base=0
        factor=self.strength/100
        confidence=1-exp(-self.mass/2.4)
        relevant=min(1,positive/.43)
        penalty=.60*min(1,negative/.50)*(1-exp(-self.negative_mass/2.4))
        value=base*(1-factor*confidence)+100*factor*(confidence*relevant-penalty)
        if self.votes.get(pid)==-1:
            value=0
        words=strongest(shared,3)
        affinity=min(1,self.strength/40)*(positive*min(1,self.mass)-penalty)
        pick.update(score=round(max(0,min(100,value)),1),base=base,affinity=round(affinity,4))
        pick['available'].append('interest')
        if self.votes.get(pid)==-1:
            pick['reasons'].insert(0,'已选择少推荐')
        elif words and positive>.012:
            label=self.origin[words[0][0]]
            reason={'搜索':'匹配搜索','搜索后选阅':'与你搜索后选阅的论文相似','主动关注':'匹配主动关注','感兴趣':'与你感兴趣的论文相似','标为已读':'与已读论文相似',
                    '高亮':'与高亮过的论文相似','有效阅读':'与你读过的论文相似','历史阅读':'与历史阅读相似'}
            pick['reasons'].insert(0,reason[label]+' · '+' / '.join(w for w,_ in words))
        if penalty>.03:
            pick['reasons'].append('与少推荐内容相似，已降权')

    def apply_search_priority(self,p,vector):
        if not self.search_papers or p['id'] in self.search_ids:
            return
        authors,orgs=entities(p)
        teams=(self.team_lookup(p) if self.team_lookup else {}) | orgs
        best=0
        reasons=[]
        for seed,(seed_authors,seed_orgs),seed_teams,recency in self.search_papers:
            shared_authors=authors.keys() & seed_authors.keys()
            shared_orgs=orgs.keys() & seed_orgs.keys()
            shared_teams=(teams.keys() & (seed_orgs.keys() | seed_teams.keys())) - shared_orgs
            seed_vector=self.vectors[seed['id']]
            similarity=sum(value*seed_vector.get(term,0) for term,value in vector.items())
            detail=[]
            if shared_authors:
                detail.append('同作者 · '+ '、'.join(authors[k] for k in sorted(shared_authors)[:2]))
            if shared_orgs:
                detail.append('同机构 · '+ '、'.join(orgs[k] for k in sorted(shared_orgs)[:2]))
            elif shared_teams:
                detail.append('同一榜单团队 · '+'、'.join(teams[k] for k in sorted(shared_teams)[:2]))
            if similarity>=.25:
                detail.append('与「'+seed['title'][:80]+'」内容相近')
            if detail:
                affiliation=.45 if shared_orgs else .32*bool(shared_teams)
                relevance=recency*(similarity+.65*bool(shared_authors)+affiliation)
                if relevance>best:
                    best,reasons=relevance,detail
        if reasons:
            p['pick']['search_priority']=round(best,4)
            p['pick']['reasons'].insert(0,'基于搜索后选阅 · '+' · '.join(reasons))


@interests.get('/api/interests')
def get_profile():
    limit=max(10,min(MAX_ROWS,request.args.get('limit',20,type=int)))
    with db.database() as conn:
        library=[dict(id=r[0],title=r[1],summary=r[2],topics=json.loads(r[3])) for r in conn.execute(
            "SELECT id,json_extract(meta,'$.title'),json_extract(meta,'$.summary'),json_extract(meta,'$.topics') FROM papers")]
    return jsonify(Profile(library,inspect=True).describe(limit))


@interests.post('/api/interests')
def change_profile():
    d=request.json
    if not isinstance(d,dict):
        abort(400,'请检查操作')
    action=d.get('action')
    if action=='search' and isinstance(d.get('q'),str):
        remember_search(d['q'])
        return jsonify(ok=True)
    with db.database() as conn:
        if action=='clear':
            conn.execute('DELETE FROM interest_signals')
        elif action in ('pin','unpin'):
            update_keywords(conn,action,d.get('q'))
        elif action=='prefer_surveys' and type(d.get('value')) is bool:
            conn.execute("INSERT OR REPLACE INTO settings VALUES('interest_prefer_surveys',?)",
                         ('1' if d['value'] else '0',))
        elif action=='remove' and type(d.get('id')) is int and 0<d['id']<2**63:
            conn.execute('DELETE FROM interest_signals WHERE id=?',(d['id'],))
        elif action=='pause' and type(d.get('paused')) is bool:
            conn.execute("UPDATE settings SET value=? WHERE key='learn_interests'",('0' if d['paused'] else '1',))
        elif action=='strength' and type(d.get('value')) is int and 0<=d['value']<=75:
            conn.execute("INSERT OR REPLACE INTO settings VALUES('interest_strength',?)",(str(d['value']),))
        elif action in ('vote','dwell','search_paper') and type(d.get('pid')) is int and 0<d['pid']<2**63:
            pid=d['pid']
            if not conn.execute('SELECT 1 FROM papers WHERE id=?',(pid,)).fetchone():
                abort(404,'没有这篇论文')
            if action=='vote':
                if type(d.get('value')) is not int or d['value'] not in (-1,0,1):
                    abort(400,'请检查反馈')
                if conn.execute("SELECT value FROM settings WHERE key='learn_interests'").fetchone()[0]=='0':
                    abort(400,'学习已暂停，可在兴趣画像中恢复')
            amount=d['value'] if action=='vote' else 15 if action=='dwell' else 1
            record(conn,action,pid,amount)
        else:
            abort(400,'请检查操作')
    return jsonify(ok=True)
