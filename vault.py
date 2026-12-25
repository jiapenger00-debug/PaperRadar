"""Optional, per-library Windows Credential Manager storage."""
import hashlib
import sys

from aslite import db

win32cred = None
if sys.platform == 'win32':
    try:
        import pywintypes
        import win32cred
    except ImportError:
        pass


def target(name):
    folder = hashlib.sha256(str(db.DATA).casefold().encode()).hexdigest()[:24]
    return f'PaperRadar/{folder}/{name}'


def read(name):
    if win32cred is None:
        return ''
    try:
        value = win32cred.CredRead(target(name),win32cred.CRED_TYPE_GENERIC,0)
        blob = value['CredentialBlob']
        return blob.decode('utf-16-le') if isinstance(blob,bytes) else blob
    except (pywintypes.error, UnicodeError):
        return ''


def write(name,value):
    if win32cred is None:
        raise ValueError('当前环境无法使用 Windows 凭据管理器，可改用本次会话或 .env')
    try:
        if value:
            win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC,TargetName=target(name),
                UserName='PaperRadar',CredentialBlob=value,
                Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE),0)
        else:
            win32cred.CredDelete(target(name),win32cred.CRED_TYPE_GENERIC,0)
    except pywintypes.error as exc:
        if value or exc.winerror!=1168:
            raise ValueError('Windows 凭据管理器不可用，请检查当前用户权限') from None
