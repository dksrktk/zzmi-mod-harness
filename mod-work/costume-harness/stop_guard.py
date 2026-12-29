"""Project-local Codex hooks. No shell/model calls or prompt/transcript logging."""
import json
import os
from pathlib import Path
import re
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import ROOT, STAGES, DESIGN_FILES, digest, load, need, save, sha, tree

WORKSPACE = ROOT.parents[1]
STATES = ROOT/"turns"
MAX_REPEAT = 3
MAX_BLOCKS = 6
RETRY = "의상 제작 종료 검사"
ACTIVE = ("new","refine")
REFINE_CONTEXT = ("기존작 개선 요청이다. 이전 세션의 최신 수정본과 지시·불만, 보존 기준을 확인하고 "
                  "costume-harness의 refine 명령으로 원본을 먼저 진단하라. 작업 사본만 고치고 "
                  "전후 검증과 advance의 ZIP 확인까지 진행하라.")
CONTEXT = ("새 의상 제작 요청을 추적 중이다. costume-harness 스킬의 plan과 bind로 각 작업을 연결하고 "
           "advance의 next를 처리하라. 검증 ZIP과 영수증을 확인한 뒤 완료를 보고하라.")


def request_text(prompt):
    p = prompt.rsplit("## My request:",1)[-1]
    p = re.sub(r"(?ms)^>.*?$|\x60{3}.*?\x60{3}|[“‘「].*?[”’」]|https?://\S+", " ",p)
    return re.sub(r"\s+","",p.lower())


def without_tool_actions(p):
    # Only consume verbs attached to software. A separate outfit request still counts.
    if re.search(r"검수|검증|재생|미리보기|비교",p):
        p = re.sub(r"입혀도", " ", p)
    tool = r"(?:도구|툴|뷰어|편집기|검수기|검사기|재생기|시뮬레이터|스크립트|프로그램|플러그인)"
    other_tool = re.search(tool,p)
    if not other_tool and not re.search(r"하네스|종료훅",p):
        return p
    # "찾게 만들어" describes tool behaviour. "찾아서 만들어" still requests an outfit.
    action = r"(?:검색|조회|추천|선정|분석|검사|검증|비교|분류|기록|연동)"
    p = re.sub(rf"(?:(?:찾|불러오|고르|{action}(?:하|되))(?:게|도록)|"
               rf"(?:찾을|불러올|고를|{action}(?:할|될))수있게)(?:좀|도)?(?:만들|구현)", " ", p)
    p,n = re.subn(rf"(?:하네스|종료훅|{tool}|기능)(?:자체|을|를|도|만|부터|하나|좀|먼저|새로|다시)*"
                  r"(?:만들|제작|구현|개발|수정|고쳐|고치|개선|추가)", " ", p)
    if n and other_tool:
        # Trying clothes on in the viewer is an operation of the requested tool.
        p = re.sub(r"입혀(?=서|보|볼|본뒤|가며|놓고)", " ", p)
    return p


def classify(prompt):
    p = request_text(prompt)
    # Delivery exclusions do not cancel a request to work on a copy.
    p = re.sub(r"(?:설치|배포|덮어쓰기|덮어쓰기는|원본수정)(?:는|은)?하지마","",p)
    if re.search(r"중단|멈춰|취소|그만|하지마|만들지마|여기까지|하네스.{0,4}(없이|끄|꺼|빼|제외|쓰지|사용하지)|"
                 r"직접(수정|고쳐|작업)|수동으로|부분수정|수정만|검사만|검증만|중간본만|미리보기만|"
                 r"(?:refine|리파인)(?:모드)?(?:부터|를|을|자체)?(?:구현|개발|테스트|검증|고쳐|수정)|"
                 r"어떻게|왜|가능해|알려줘|설명해|예시|만들어달라|만들어달라고|만들어주면|만들면|하면돼|하는게|할까|"
                 r"스킬만들", p):
        return "direct"
    p = without_tool_actions(p)
    if "종료훅" in p:
        return "direct"
    if (re.search(r"(?:refine|리파인)(?:모드)?(?:으로|로|해|진행|시작|재개|실행|적용|$)",p)
            or ("하네스" in p and re.search(r"기존|이전|작업본|수정본|이어받",p)
                and re.search(r"개선|디벨롭|다듬|고도화|발전시",p))):
        return "refine"
    if re.search(r"(기존|지금|이)(모드|의상).{0,15}(다시만들|고쳐|수정|바꿔)|색(상)?(을|만)?입혀",p):
        return "direct"
    if "하네스" in p and re.search(r"이어서|계속|재개",p):
        return "resume"
    if re.search(r"(?:만들어|만들자|만들기|만들렴|만들래|제작해|제작하라|제작시작|제작부탁|이식해|입혀|입히자|씌워|구현해)",p):
        if re.search(r"(?:소매|기장|깃|길이|색상?|저기|여기|부분|장식|토글|파츠|단추|넥타이|허리띠|패널|밑단)(?:만|을?좀|를?좀)",p):
            return "direct"
        if re.search(r"모드|(?:[두세네]|\d+)벌|zzmi|xxmi|의상|코스튬|스킨|이옷|이착장|입혀|입히자|"
                     r"이거.{1,14}(?:에|한테)만들|벨리나에|벨리나한테",p):
            return "new"
    return "direct"


def session_file(session):
    return STATES/(digest(session)+".json")


def register(job, spec, *, create=False, previous=None):
    """Polling an older job cannot take ownership of a newer revision."""
    session = os.getenv("CODEX_THREAD_ID") or os.getenv("CODEX_SESSION_ID")
    if not session or spec["scope"] not in ACTIVE:
        return
    path=session_file(session)
    if not path.exists() and create and WORKSPACE in job.resolve().parents:
        save(path,dict(mode=spec["scope"],scope=spec["scope"],turn=None,started=time.time_ns(),
                       jobs={},expected=1,blocks=0,repeats=0))
    if not path.exists():
        return
    state=load(path)
    if state["mode"]!=spec["scope"] or WORKSPACE not in job.resolve().parents:
        return
    key=digest([spec["baseline"],spec["outfit"]])
    if (job/"superseded.json").exists():
        return False
    active=state["jobs"].get(key)
    if active and Path(active)!=job.resolve():
        if not create or previous is None or Path(active)!=previous.resolve():
            return False
    state["jobs"][key]=str(job.resolve())
    save(path,state)
    return True


def final_check(job, started, scope=None):
    """Validate the current release independently of text in the assistant's answer."""
    frozen=load(job/"plan.json")
    kind=frozen["spec"]["scope"]
    need(kind in ACTIVE and (not scope or kind==scope) and digest(frozen)==load(job/"seal.json"),"plan")
    src=load(job/"candidate.json")
    key=src.pop("id")
    need(key==digest(src) and src["plan"]==digest(frozen),"candidate")
    result=load(job/"result.json")
    need(result["candidate"]==key,"stale")
    if kind=="refine" and src.get("diagnostic"):
        return "기준본 진단 단계. result.json의 next에 따라 작업 사본 개선 후 bind",digest(result["next"])
    failed=[s for s in STAGES if result["summary"][s]!="clear" and not (
        result["summary"][s]=="na" and (s=="H09" or
        (s=="H12" and frozen["spec"].get("panel") is False and frozen["spec"].get("panel_exception"))))]
    if failed:
        return ",".join(failed),digest([key,failed,result.get("measurements")])
    need(result["allowed"] is True and not result["blockers"] and src["build"],"release")
    if kind=="refine":
        need(tree(frozen["spec"]["baseline"])==frozen["baseline"],"baseline changed")
        need(src["before"]==result["diagnosis"]==load(job/"before-seal.json")==digest(load(job/"before.json"))
             and not result["regressions"],"refinement evidence")
    receipt=job/"receipts"/(key+".json")
    need(receipt.stat().st_mtime_ns>=started and load(receipt)==result,"receipt")
    data=load(job/"measurements.json")
    need(digest(data)==result["measurements"],"measurements")
    packet=result["packet"]
    board=load(job/"blind.json")
    if frozen["spec"].get("direction"):
        design_files=DESIGN_FILES if frozen['spec'].get('design_review') else ()
        for p in (ROOT/"preferences.md",job/"sources.json",job/"direction-feedback.txt",job/"wear.json",
                  *(job/name for name in design_files)):
            need(result["directionInputs"].get(p.name)==(sha(p) if p.exists() else None),"changed direction")
        key_round=result["direction"]
        need(key_round and board["direction"]==key_round and re.fullmatch("[0-9a-f]{64}",key_round),"direction")
        record=load(job/"direction"/"rounds"/(key_round+".json"))
        need(record["candidate"]==key and record["decision"]["action"]=="ready","unresolved visual review")
    need(board.get("comparison_digest")==digest({s["key"]:s for s in data["shots"]}),"visual evidence")
    need(re.fullmatch("[0-9a-f]{64}",packet) and digest(board)==packet,"review")
    for shot in board["shots"]:
        if "before" in shot:
            need(sha(shot["before"])==shot["before_sha"],"changed baseline image")
        for field in ("image","reference"):
            need(sha(shot[field])==shot[field+"_sha"],"changed review image")
    review=load(job/("review-"+packet+".json"))
    need(review["packet"]==packet and review["status"]=="clear"
         and review["reviewer"]!=frozen["spec"]["maker"],"review")
    need(tree(src["mod"])==src["files"]==result["files"]==tree(job/"verified"/key),"files")
    package=job/"packages"/(key+".zip")
    manifest=package.with_suffix(".json")
    need(manifest.stat().st_mtime_ns>=started,"stale archive")
    proof=load(manifest)
    need(proof["review"]==digest(review) and proof["candidate"]==key and proof["report"]==digest(result)
         and proof["zip"]==sha(package),"package")
    return "",key


def inspect(state):
    if not state["jobs"]:
        if state.get("mode")=="refine":
            return "기존작 미등록. 최신 기준본을 확인하고 harness.py refine으로 진단부터 시작해.", "missing"
        return "작업 미등록. 새 제작 요청의 plan과 bind부터 실행해.", "missing"
    reasons=[]
    progress=[]
    remaining=state.get("expected",1)-len(state["jobs"])
    if remaining>0:
        reasons.append(f"의상 {remaining}벌 미등록. 각 의상의 plan을 따로 실행해.")
    for index,entry in enumerate(state["jobs"].values(),1):
        job=Path(entry).resolve()
        try:
            need(WORKSPACE in job.parents,"location")
            issue,signature=final_check(job,state["started"],state.get("mode"))
        except (OSError,KeyError,ValueError,TypeError,AttributeError):
            issue="현재 후보의 검증 기록 또는 ZIP이 없거나 변경됨"
            signature="unverified"
        if issue:
            reasons.append(f"{index}번 작업 {issue}")
        progress.append(signature)
    return " / ".join(reasons),digest(progress)


def parked(state):
    """Only trust waits recorded for the exact current candidate, not assistant prose."""
    if len(state["jobs"])<state.get("expected",1):
        return
    reasons=[]
    for entry in state["jobs"].values():
        job=Path(entry)
        try:
            if (job/"supervisor.json").exists():
                from supervisor_lock import active
                run=load(job/"supervisor.json")
                if (run.get("owner")==state["started"] and run.get("phase") in
                        ("starting","checking","checked","making","checking_edits","rechecking",
                         "capturing","evaluating","sculpting")
                        and not (job/"pause.json").exists() and not (job/"superseded.json").exists()
                        and run.get("candidate")==load(job/"candidate.json")["id"] and active(job)):
                    reasons.append("자율 제작 실행 중")
                    continue
            status=load(job/"control.json")
            report=load(job/"result.json")
            if (job/"control.json").stat().st_mtime_ns<state["started"]:
                return
            if status["candidate"]!=report["candidate"] or status["candidate"]!=load(job/"candidate.json")["id"]:
                return
            if status["report"]!=digest(report):
                return
            if tree(report["mod"])!=report["files"]:
                return
            if report["allowed"]:
                if final_check(job,state["started"],state["mode"])[0]:
                    return
                continue
            reason=status["state"]
            if reason=="deadline" and status["until"]<=time.time():
                reasons.append("마감")
            elif reason=="held" and report.get("next") and report["next"][0]["action"]=="held":
                step=report["next"][0]
                if step.get("round"):
                    issued=next(x for x in report["checks"]["H13"] if x["check"]=="subscription direction")
                    if (report.get("direction")!=step["round"] or issued["status"]!="incomplete"
                            or issued["evidence"]["action"]!="held"):
                        return
                    reasons.append("외형 재평가 보류")
                else:
                    import run_limits
                    if not run_limits.exhausted(job):
                        return
                    reasons.append("구독 예산 소진")
            elif (reason in ("await_review","review_error","reviewing") and "H14" in report["blockers"]
                  and report["packet"] and not (job/("review-"+report["packet"]+".json")).exists()):
                reasons.append("독립 검토 대기")
            elif reason in ("waiting_queue","held") and any(
                    x["state"] in ("queued","running") or x["state"].startswith("held")
                    for x in report["clothJobs"].values()):
                reasons.append("공용 큐 대기")
            else:
                return
        except (KeyError,OSError,ValueError,TypeError,AttributeError):
            return
    if reasons:
        return ", ".join(sorted(set(reasons)))


def handle(event):
    session=event.get("session_id")
    cwd=Path(event["cwd"]).resolve()
    if not session or not cwd.is_relative_to(WORKSPACE) or event.get("agent_id"):
        return {}
    path=session_file(session)
    kind=event["hook_event_name"]
    turn=event.get("turn_id")
    state=load(path) if path.exists() else {}
    if kind=="UserPromptSubmit":
        prompt=event["prompt"].strip()
        if state.get("mode") in ACTIVE and state.get("retry")==digest(prompt):
            state["turn"]=turn
            save(path,state)
            return {}
        mode=classify(prompt) if event.get("permission_mode")!="plan" else "direct"
        if mode=="direct":
            if state:
                state.update(mode="direct",turn=turn)
                save(path,state)
            return {}
        jobs=state.get("jobs",{}) if mode=="resume" else {}
        expected=state.get("expected",1) if mode=="resume" else 1
        count=re.search(r"([두세네]|\d{1,2})벌(?:을|로)?(?:따로|각각|별도로)",request_text(prompt))
        if count:
            n=count[1]
            expected=int(n) if n.isdigit() else {"두":2,"세":3,"네":4}[n]
        scope=state.get("scope","new") if mode=="resume" else mode
        resume=mode=="resume" and state.get("mode")=="waiting"
        save(path,dict(mode=scope,scope=scope,turn=turn,started=time.time_ns(),jobs=jobs,
                       expected=expected,blocks=state["blocks"] if resume else 0,
                       repeats=state["repeats"] if resume else 0,signature=state.get("signature") if resume else None))
        return dict(hookSpecificOutput=dict(hookEventName=kind,
                    additionalContext=REFINE_CONTEXT if scope=="refine" else CONTEXT))
    if kind=="Interrupt" and state.get("mode")=="waiting" and "자율 제작" in state.get("issue",""):
        state.update(mode="interrupted")
        save(path,state)
        return {}
    if state.get("mode") not in ACTIVE:
        return {}
    if kind=="Interrupt":
        state.update(mode="interrupted")
        save(path,state)
        return {}
    if kind!="Stop" or (turn and state.get("turn") and turn!=state["turn"]
                        and not event.get("stop_hook_active")):
        return {}
    issue,signature=inspect(state)
    # A user edit/interrupt may have arrived during large file checks.
    if load(path)!=state:
        return {}
    if not issue:
        state.update(mode="verified")
        save(path,state)
        return {}
    reason=parked(state)
    if reason:
        if load(path)!=state:
            return {}
        state.update(mode="waiting",issue=reason)
        save(path,state)
        return dict(systemMessage="의상 하네스 미완료. "+reason+". 재시도 횟수는 유지합니다.")
    if state.get("lastChance"):
        state.update(mode="incomplete",issue=issue)
        save(path,state)
        return dict(systemMessage="의상 하네스 미완료. 자동 재시도 한도 도달. "+issue)
    state["blocks"]+=1
    state["repeats"]=state["repeats"]+1 if signature==state.get("signature") else 1
    state["lastChance"]=state["blocks"]>=MAX_BLOCKS or state["repeats"]>=MAX_REPEAT
    reason=f"{RETRY} {state['blocks']}회. {issue} "
    if state["lastChance"]:
        reason+="재시도 한도에 도달했다. 미완료 상태와 막힌 원인, 재개 지점을 사용자에게 보고하라. 완료 선언과 납품은 금지한다."
    else:
        reason+=("원래 허용된 작업 범위에서 result.json의 next를 처리하라. revise는 최신 사본을 실제로 고치고 "
                 "recapture는 필요한 시점을 보완해 bind·measure·control로 다시 대조하라. "
                 "권한·검수·증거를 꾸미지 말고 사용자 중단이나 직접 수정 지시를 우선하라. "
                 "사용자 입력이 꼭 필요하면 질문 도구로 요청하라. 원래 요청의 도구 제한을 지켜라.")
    state.update(signature=signature,retry=digest(reason),issue=issue)
    save(path,state)
    return dict(decision="block",reason=reason)


if __name__=="__main__":
    try:
        response=handle(json.load(sys.stdin))
    except Exception as error:
        response=dict(systemMessage="의상 종료 검사 오류. 검증되지 않음. "+type(error).__name__)
    print(json.dumps(response))
