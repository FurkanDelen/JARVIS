from __future__ import annotations
import re, uuid
from dataclasses import dataclass, field
from enum import Enum

MAX_PROJECT_ID_LEN = 64; MAX_INSTRUCTION_LEN = 8000; MAX_WORKSPACE_LEN = 512
MAX_SUMMARY_LEN = 4000; MAX_TEST_OUTPUT_LEN = 8000; MAX_ERROR_LEN = 2000
MAX_FILES_COUNT = 200; MAX_REQUIREMENTS = 100; MAX_PAYLOAD_BYTES = 256000

class MsgType(str, Enum):
    TASK = "task"; RESULT = "result"; HEARTBEAT = "heartbeat"
    CANCEL = "cancel"; ERROR = "error"

VALID_MSG_TYPES = {m.value for m in MsgType}

class TaskState(str, Enum):
    QUEUED = "QUEUED"; RUNNING = "RUNNING"; WAITING_RESULT = "WAITING_RESULT"
    COMPLETED = "COMPLETED"; FAILED = "FAILED"; CANCELLED = "CANCELLED"

_NR = re.compile(r"[\x00\x1a]"); _IR = re.compile(r"[|;&`$\(\)\n\r]")
_PR = re.compile(r"(\.\.[\\/]|%2e%2e|%2f|%5c)", re.I)
_PIDR = re.compile(r"^[a-zA-Z0-9_\-]{1,64}$"); _IT = (1, 10000)

def _hn(s): return bool(_NR.search(s))
def _hi(s): return bool(_IR.search(s))
def _hp(s): return bool(_PR.search(s))

class ProtocolError(ValueError): pass

def _v(val, name, mx, inj=True, pth=True):
    if val is None: raise ProtocolError(f"'{name}' eksik")
    if not isinstance(val, str): raise ProtocolError(f"'{name}' str olmali")
    if _hn(val): raise ProtocolError(f"'{name}' null byte")
    if len(val) > mx: raise ProtocolError(f"'{name}' cok uzun")
    if not inj and _hi(val): raise ProtocolError(f"'{name}' injection")
    if not pth and _hp(val): raise ProtocolError(f"'{name}' path traversal")
    return val

@dataclass
class TestResult:
    passed: int = 0; failed: int = 0; command: str = ""; output: str = ""
    @classmethod
    def from_dict(cls, d):
        if not isinstance(d, dict): raise ProtocolError("tests dict olmali")
        p2 = d.get("passed",0); f2 = d.get("failed",0)
        c2 = d.get("command",""); o2 = d.get("output","")
        if not isinstance(p2,int) or p2<0: raise ProtocolError("tests.passed gecersiz")
        if not isinstance(f2,int) or f2<0: raise ProtocolError("tests.failed gecersiz")
        _v(c2,"tests.command",512); _v(o2,"tests.output",MAX_TEST_OUTPUT_LEN)
        return cls(passed=p2,failed=f2,command=c2,output=o2[:MAX_TEST_OUTPUT_LEN])
    def to_dict(self):
        return {"passed":self.passed,"failed":self.failed,"command":self.command,"output":self.output}

@dataclass
class TaskMessage:
    type: str; project_id: str; iteration: int; instruction: str; workspace: str
    requirements: list = field(default_factory=list)
    msg_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    # Optional: user-specified project directory (--dir / proje: flag)
    # Empty string means "use JARVIS workspace" — backward compatible
    target_workspace: str = field(default="")
    @classmethod
    def create(cls, project_id, iteration, instruction, workspace, requirements=None,
               target_workspace=""):
        _v(project_id,"project_id",MAX_PROJECT_ID_LEN,inj=False,pth=False)
        if not _PIDR.match(project_id): raise ProtocolError(f"project_id gecersiz")
        if not isinstance(iteration,int) or not (_IT[0]<=iteration<=_IT[1]):
            raise ProtocolError(f"iteration gecersiz")
        _v(instruction,"instruction",MAX_INSTRUCTION_LEN)
        _v(workspace,"workspace",MAX_WORKSPACE_LEN,inj=False,pth=False)
        reqs = requirements or []
        if not isinstance(reqs,list): raise ProtocolError("requirements liste olmali")
        if len(reqs)>MAX_REQUIREMENTS: raise ProtocolError("requirements cok fazla")
        cleaned=[_v(r,f"req[{i}]",512) for i,r in enumerate(reqs)]
        # Validate target_workspace — must be absolute path string or empty
        tw = str(target_workspace or "").strip()
        if tw and (len(tw) > MAX_WORKSPACE_LEN or "\x00" in tw):
            tw = ""
        return cls(type=MsgType.TASK.value,project_id=project_id,iteration=iteration,
                   instruction=instruction,workspace=workspace,requirements=cleaned,
                   target_workspace=tw)
    def to_dict(self):
        d = {"type":self.type,"project_id":self.project_id,"iteration":self.iteration,
             "instruction":self.instruction,"workspace":self.workspace,
             "requirements":self.requirements,"msg_id":self.msg_id}
        if self.target_workspace:
            d["target_workspace"] = self.target_workspace
        return d
    @classmethod
    def from_dict(cls, d):
        if not isinstance(d,dict): raise ProtocolError("Mesaj dict olmali")
        if d.get("type")!=MsgType.TASK.value:
            raise ProtocolError(f"Beklenen type=task")
        return cls.create(project_id=d.get("project_id"),iteration=d.get("iteration"),
                          instruction=d.get("instruction"),workspace=d.get("workspace"),
                          requirements=d.get("requirements",[]))

@dataclass
class ResultMessage:
    type: str; project_id: str; iteration: int; status: str; summary: str
    changed_files: list; tests: TestResult; error: object
    msg_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    VALID_STATUSES = frozenset({"success","failure"})
    @classmethod
    def from_dict(cls, d):
        if not isinstance(d,dict): raise ProtocolError("Mesaj dict olmali")
        if d.get("type")!=MsgType.RESULT.value: raise ProtocolError("Beklenen type=result")
        pid=d.get("project_id","")
        _v(pid,"project_id",MAX_PROJECT_ID_LEN,inj=False,pth=False)
        if not _PIDR.match(pid): raise ProtocolError(f"project_id gecersiz")
        itr=d.get("iteration")
        if not isinstance(itr,int) or not (_IT[0]<=itr<=_IT[1]):
            raise ProtocolError(f"iteration gecersiz")
        st=d.get("status")
        if st not in cls.VALID_STATUSES: raise ProtocolError(f"status gecersiz")
        summ=_v(d.get("summary",""),"summary",MAX_SUMMARY_LEN)
        cf=d.get("changed_files",[])
        if not isinstance(cf,list): raise ProtocolError("changed_files liste olmali")
        if len(cf)>MAX_FILES_COUNT: raise ProtocolError("changed_files cok fazla")
        cleaned=[_v(f,f"cf[{i}]",MAX_WORKSPACE_LEN,pth=False) for i,f in enumerate(cf)]
        tests=TestResult.from_dict(d.get("tests",{}))
        er=d.get("error"); err=_v(str(er),"error",MAX_ERROR_LEN) if er is not None else None
        return cls(type=MsgType.RESULT.value,project_id=pid,iteration=itr,status=st,
                   summary=summ,changed_files=cleaned,tests=tests,error=err,
                   msg_id=d.get("msg_id",str(uuid.uuid4())))
    def to_dict(self):
        return {"type":self.type,"project_id":self.project_id,"iteration":self.iteration,
                "status":self.status,"summary":self.summary,"changed_files":self.changed_files,
                "tests":self.tests.to_dict(),"error":self.error,"msg_id":self.msg_id}

@dataclass
class HeartbeatMessage:
    type: str; project_id: str; client_id: str
    msg_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    @classmethod
    def from_dict(cls, d):
        if not isinstance(d,dict): raise ProtocolError("Mesaj dict olmali")
        if d.get("type")!=MsgType.HEARTBEAT.value: raise ProtocolError("Beklenen type=heartbeat")
        pid=d.get("project_id",""); cid=d.get("client_id","")
        _v(pid,"project_id",MAX_PROJECT_ID_LEN,inj=False)
        _v(cid,"client_id",MAX_PROJECT_ID_LEN,inj=False)
        return cls(type=MsgType.HEARTBEAT.value,project_id=pid,client_id=cid,
                   msg_id=d.get("msg_id",str(uuid.uuid4())))
    def to_dict(self):
        return {"type":self.type,"project_id":self.project_id,
                "client_id":self.client_id,"msg_id":self.msg_id}

@dataclass
class CancelMessage:
    type: str; project_id: str; reason: str = ""
    msg_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    @classmethod
    def from_dict(cls, d):
        if not isinstance(d,dict): raise ProtocolError("Mesaj dict olmali")
        if d.get("type")!=MsgType.CANCEL.value: raise ProtocolError("Beklenen type=cancel")
        pid=d.get("project_id",""); _v(pid,"project_id",MAX_PROJECT_ID_LEN,inj=False)
        reason=_v(d.get("reason",""),"reason",512)
        return cls(type=MsgType.CANCEL.value,project_id=pid,reason=reason,
                   msg_id=d.get("msg_id",str(uuid.uuid4())))
    def to_dict(self):
        return {"type":self.type,"project_id":self.project_id,
                "reason":self.reason,"msg_id":self.msg_id}

@dataclass
class ErrorMessage:
    type: str; project_id: str; error: str
    msg_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    @classmethod
    def from_dict(cls, d):
        if not isinstance(d,dict): raise ProtocolError("Mesaj dict olmali")
        if d.get("type")!=MsgType.ERROR.value: raise ProtocolError("Beklenen type=error")
        pid=d.get("project_id",""); err=d.get("error","")
        _v(pid,"project_id",MAX_PROJECT_ID_LEN,inj=False); _v(err,"error",MAX_ERROR_LEN)
        return cls(type=MsgType.ERROR.value,project_id=pid,error=err,
                   msg_id=d.get("msg_id",str(uuid.uuid4())))
    def to_dict(self):
        return {"type":self.type,"project_id":self.project_id,
                "error":self.error,"msg_id":self.msg_id}

def parse_message(d):
    if not isinstance(d,dict): raise ProtocolError("Mesaj dict olmali")
    t=d.get("type")
    if t not in VALID_MSG_TYPES: raise ProtocolError(f"Bilinmeyen tip:{t!r}")
    return {MsgType.TASK.value:TaskMessage.from_dict,
            MsgType.RESULT.value:ResultMessage.from_dict,
            MsgType.HEARTBEAT.value:HeartbeatMessage.from_dict,
            MsgType.CANCEL.value:CancelMessage.from_dict,
            MsgType.ERROR.value:ErrorMessage.from_dict}[t](d)
