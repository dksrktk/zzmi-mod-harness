"""Stop/steering tests use a private state directory and isolated costume fixtures."""
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from common import ROOT, load, save
import harness
import stop_guard as guard
import test_harness


class StopTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for target in (patch.object(guard,"STATES",self.root/"turns"),
                       patch.dict(os.environ,CODEX_THREAD_ID="one")):
            target.start()
            self.addCleanup(target.stop)
        self.path=guard.session_file("one")
        self.submit("이거 벨리나에 만들어줘")

    def event(self,kind="Stop",session="one",turn="a",**kwargs):
        return guard.handle(dict(hook_event_name=kind,session_id=session,cwd=str(ROOT),
                                 turn_id=turn,**kwargs))

    def submit(self,prompt,**kw):
        return self.event("UserPromptSubmit",prompt=prompt,**kw)

    def test_route(self):
        for p in ("이 사진으로 의상 모드 만들어줘","세 벌 따로 만들어","이거 입혀줘",
                  "이거 야나기에 만들어줘","첨부 파일\n## My request:\n벨리나에 이 옷 이식해줘"):
            self.assertEqual(guard.classify(p),"new",p)
        for p in ("모드 만들어달라고 하면 돼?","모드 만들어줘 하네스 없이",
                  "의상 소매만 다시 만들어","기존 모드 소매 줄이고 색 바꿔",
                  "‘이거 입혀줘’라고 하면?", "여기까지", "이 모드 하네스 만들어줘",
                  "여기에 모드 만든 거 보여줘","기존 모드 왼쪽 소매 다시 만들어줘","이 색 입혀줘"):
            self.assertEqual(guard.classify(p),"direct",p)

    def test_tool_requests(self):
        for prompt in (
            "ㅇㅇ 그럼 공통 동작 검수 도구부터 만들어봐. 아스트라랑 이블린 찍어둔 모션 전부 불러와서 "
            "원하는 의상 입히고 구간 반복하면서 관통이랑 수정 전후 직접 비교할 수 있게 해봐.",
            "의상 관통 검사 툴을 만들어줘",
            "ZZMI 모드 비교 뷰어도 구현해줘",
            "의상을 입혀서 동작을 볼 수 있는 검수 도구를 제작해줘",
            "동작 검수 도구에 의상을 입혀 보고 비교하는 기능을 만들어줘",
            "기존 모드 검증 스크립트부터 만들어 봐",
            "수녀복만 따로 하지 말고 어떤 의상을 입혀도 실제 게임에서 쓰는 셰이더까지 돌려서 검수할 수 있게 해봐.",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.submit(prompt),{})
                self.assertEqual(self.event(stop_hook_active=True),{})
        for prompt in ("검수 도구로 확인할 새 의상 만들어줘", "뷰어에서 본 이 옷 입혀줘",
                       "어떤 의상을 입혀도 검수되게 해주고 아스트라 새 의상도 만들어줘",
                       "검수 도구를 만들고 새 의상도 만들어줘", "새 의상 만들어줘. 비교 툴도 만들어줘"):
            self.assertEqual(guard.classify(prompt),"new",prompt)
        self.assertEqual(guard.classify("검수 도구로 기존 의상 리파인해줘"),"refine")

    def test_harness_actions_and_outfit_requests(self):
        request="그럼 하네스에서 레퍼런스 의상 분석 할 때 원단을 저기서 찾게 만들어봐"
        for prompt in (request,
                       "의상 제작 하네스에 원단 검색 기능을 구현해줘",
                       "하네스에서 의상 부위별로 재질을 자동 추천하도록 만들어줘",
                       "하네스에서 의상 원단 검색할 수 있게 만들어줘",
                       "하네스에서 의상에 맞는 원단을 찾을 수 있게 만들어봐",
                       "종료 훅이 실제 의상 제작 요청을 잡는지 검증해봐",
                       "의상 분석할 때 원단 라이브러리를 검색할 수 있게 하네스를 고쳐줘",
                       "하네스에서 의상 모드의 소재가 자동으로 검증되게 만들어줘"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.submit(prompt),{})
                self.assertEqual(self.event(stop_hook_active=True),{})
        for prompt in ("하네스에서 이 사진처럼 의상 만들어줘",
                       "하네스로 원단 찾아서 벨리나에 새 의상 예쁘게 만들어봐",
                       "하네스에서 레퍼런스 의상 분석하고 원단 찾아서 이 옷 입혀줘",
                       "하네스 수정하고 이 의상도 만들어줘",
                       "하네스 수정하고 이 옷 입혀보자",
                       "종료 훅을 고치고 이 사진으로 새 의상 만들어줘",
                       "이 의상 만들어줘. 하네스도 고쳐줘",
                       request+". 그리고 이거 야나기에 만들어줘",
                       "새 의상 만들어주고 "+request):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.submit(prompt)["hookSpecificOutput"]["additionalContext"],guard.CONTEXT)
                self.assertEqual(self.event()["decision"],"block")
        self.assertEqual(guard.classify(request+". 기존 의상도 refine으로 진행해"),"refine")

    def test_omission_and_retry_limit(self):
        for i in range(guard.MAX_REPEAT):
            r=self.event(last_assistant_message="완료, 모든 검사 통과",stop_hook_active=i>0)
            self.assertEqual(r["decision"],"block")
            self.submit(r["reason"])
        self.assertIn("미완료",self.event()["systemMessage"])
        self.assertEqual(load(self.path)["mode"],"incomplete")

    def test_interruption_and_session_separation(self):
        self.assertEqual(self.event(session="two"),{})
        self.assertEqual(self.event(turn="old"),{})
        self.assertEqual(self.event("Interrupt"),{})
        self.assertEqual(self.event(),{})
        self.assertEqual(load(self.path)["mode"],"interrupted")

    def test_direct_edit_then_resume(self):
        self.assertEqual(self.event()["decision"],"block")
        self.submit("이제 소매만 좀 줄여")
        self.assertEqual(self.event(stop_hook_active=True),{})
        self.submit("하네스 이어서 진행")
        self.assertEqual(self.event()["decision"],"block")
        self.assertEqual(load(self.path)["blocks"],1)

    def test_plan_cli_and_failed_stages(self):
        self.submit("세 벌 따로 만들어")
        spec,data,mod,build=test_harness.fixture(self.root)
        job=self.root/"job"
        path=self.root/"input.json"
        save(path,spec)
        with patch.object(sys,"argv",["harness.py","plan",str(job),str(path)]),redirect_stdout(StringIO()):
            harness.cli()
        self.assertEqual(list(load(self.path)["jobs"].values()),[str(job)])
        self.assertIn("2벌 미등록",self.event()["reason"])
        harness.bind(job,mod)
        harness.evaluate(job)
        self.assertIn("H14",self.event()["reason"])
        self.submit("소매만 수정해")
        guard.register(job,spec)
        self.assertEqual(self.event(),{})

    def test_full_release_and_invalidations(self):
        fixture=test_harness.Stages()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        job=fixture.job
        guard.register(job,fixture.spec)
        with redirect_stdout(StringIO()):
            self.assertEqual(harness.advance(job,0),0)
        state=load(self.path)
        self.assertEqual(self.event(),{})
        self.assertEqual(load(self.path)["mode"],"verified")
        self.assertTrue(guard.inspect(dict(state,started=10**21))[0])
        paths=[job/"packages"/(fixture.key+".zip"),job/"measurements.json",
               job/"receipts"/(fixture.key+".json"),fixture.review,fixture.mod/"Test.ini",
               job/"verified"/fixture.key/"Test.ini",Path(load(job/"blind.json")["shots"][0]["image"])]
        for path in paths:
            original=path.read_bytes()
            path.write_bytes(b"modified")
            self.assertTrue(guard.inspect(state)[0],path)
            path.write_bytes(original)
        self.assertFalse(guard.inspect(state)[0])
        second=dict(fixture.spec,outfit="other")
        save(self.path,state)
        guard.register(self.root/"other",second)
        self.assertIn("2번",self.event()["reason"])
