"""Exercise deadlines with real subprocess and detached child processes."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[1]
APP=ROOT/"compile_script/lede-firmware-budget.py"
WORKFLOW=ROOT/".github/workflows/build-multi-platform.yml"

STUB='''#!/usr/bin/env python3
import os, sys, subprocess, time
from pathlib import Path
with open(os.environ["CALLS"],"a") as stream:
    stream.write(" ".join(sys.argv[1:])+"\\n")
mode=os.environ["MODE"]
serial="-j1" in sys.argv
if mode=="success": sys.exit(0)
if mode=="retry": sys.exit(0 if serial else 2)
if mode=="exit124": sys.exit(2 if serial else 124)
if mode=="fail": sys.exit(2)
if mode=="serial-timeout" and not serial: sys.exit(2)
# Make an actual new session that survives a signal to make's process group.
code="import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(120)"
child=subprocess.Popen([sys.executable,"-c",code],start_new_session=True)
Path(os.environ["CHILD_PID"]).write_text(str(child.pid))
if mode=="orphan": sys.exit(0)
time.sleep(120)
'''

WRAPPER='''import importlib.util,sys,time
spec=importlib.util.spec_from_file_location("budget",sys.argv[1]);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
m.TERM_GRACE=.2;m.KILL_GRACE=1;m.POLL=.01
sys.exit(m.main(time.time()+float(sys.argv[2]),4))
'''


class Budget(unittest.TestCase):
    def fixture(self, mode, seconds=3):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        w=Path(temp.name)
        fake=w/"make";fake.write_text(STUB);fake.chmod(0o755)
        out=w/"output";out.touch()
        env={**os.environ,"PATH":str(w)+os.pathsep+os.environ["PATH"],"CALLS":str(w/"calls"),
             "CHILD_PID":str(w/"child"),"GITHUB_OUTPUT":str(out),"MODE":mode}
        args=[sys.executable,"-c",WRAPPER,str(APP),str(seconds)]
        return w,env,args

    def child_gone(self,w):
        pid=int((w/"child").read_text())
        try:
            os.kill(pid,0)
        except ProcessLookupError:
            return
        # Do not leave the test's own detached worker alive on error.
        os.kill(pid,signal.SIGKILL)
        self.fail("detached compiler worker survived supervisor")

    def run_case(self,mode,expected,calls,checkpoint=False,seconds=3,child=False):
        w,env,args=self.fixture(mode,seconds)
        r=subprocess.run(args,env=env,capture_output=True,text=True,timeout=8)
        if child:self.child_gone(w)
        self.assertEqual(r.returncode,expected,r.stdout+r.stderr)
        self.assertEqual((w/"calls").read_text().splitlines(),calls)
        self.assertEqual((w/"output").read_text(),"checkpoint_safe=true\n" if checkpoint else "")

    def test_success_and_normal_failure_keep_semantics(self):
        parallel="CCACHE_COMPILERCHECK=content -j4"
        serial="CCACHE_COMPILERCHECK=content -j1 V=s"
        self.run_case("success",0,[parallel])
        self.run_case("retry",0,[parallel,serial])
        self.run_case("fail",2,[parallel,serial])
        self.run_case("exit124",2,[parallel,serial])

    def test_parallel_deadline_stops_detached_children_and_no_serial(self):
        self.run_case("timeout",124,["CCACHE_COMPILERCHECK=content -j4"],True,1,True)

    def test_serial_timeout_after_ordinary_failure_does_not_checkpoint(self):
        self.run_case("serial-timeout",124,["CCACHE_COMPILERCHECK=content -j4",
                      "CCACHE_COMPILERCHECK=content -j1 V=s"],False,1,True)

    def test_unexpected_background_process_on_nominal_success_not_published(self):
        self.run_case("orphan",1,["CCACHE_COMPILERCHECK=content -j4"],False,3,True)

    def test_external_cancellation_stops_workers_but_never_checkpoints(self):
        w,env,args=self.fixture("timeout",30)
        proc=subprocess.Popen(args,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            limit=time.monotonic()+3
            while not (w/"child").exists() and time.monotonic()<limit:
                time.sleep(.02)
            self.assertTrue((w/"child").exists())
            proc.send_signal(signal.SIGTERM)
            proc.communicate(timeout=4)
            self.child_gone(w)
            self.assertNotEqual(proc.returncode,0)
            self.assertEqual((w/"output").read_text(),"")
        finally:
            if proc.poll() is None:
                proc.kill();proc.wait()

    def test_no_budget_no_compile_or_checkpoint(self):
        w,env,args=self.fixture("success",-1)
        r=subprocess.run(args,env=env,capture_output=True,text=True,timeout=3)
        self.assertEqual(r.returncode,124)
        self.assertFalse((w/"calls").exists())
        self.assertEqual((w/"output").read_text(),"")

    def test_workflow_keeps_failure_checkpoint_narrow(self):
        wf=yaml.load(WORKFLOW.read_text(),Loader=yaml.BaseLoader)
        steps=wf["jobs"]["build"]["steps"]; by={s["name"]:s for s in steps}
        deadline=steps[0]
        self.assertIn("matrix.value.PLATFORM == 'lede' && env.CACHE_ALLOWED == 'true'",deadline["if"])
        self.assertIn("5*3600 + 43*60",deadline["run"])
        restore=by["Restore compiler objects"]["with"]
        self.assertEqual(restore["key"],"cc-v2-${{ steps.keys.outputs.ccache_key }}-${{ steps.keys.outputs.build_key }}")
        keys=restore["restore-keys"].splitlines()
        self.assertEqual(keys[0],"cc-v2-${{ steps.keys.outputs.ccache_key }}-")
        self.assertIn("cc-v2-failed-{0}-{1}-",keys[1]);self.assertIn("cc-v2-failed-{0}-",keys[2])
        self.assertTrue(all("matrix.value.PLATFORM == 'lede'" in k for k in keys[1:]))
        guard=by["Check incomplete LEDE compiler cache"]
        for condition in ("failure()", "!cancelled()", "matrix.value.PLATFORM == 'lede'",
                          "env.CACHE_ALLOWED == 'true'", "steps.normalized.outcome == 'success'",
                          "steps.cc_init.outcome == 'success'", "steps.firmware.outcome == 'failure'",
                          "steps.firmware.outputs.checkpoint_safe == 'true'", "steps.cc_restore.outputs.cache-hit != 'true'"):
            self.assertIn(condition,guard["if"])
        self.assertEqual(guard["run"],"python3 ../devices/r66s/validate-ccache.py")
        save=by["Preserve incomplete LEDE compiler objects"]
        self.assertIn("failure() && !cancelled() && steps.cc_failed_check.outcome == 'success'",save["if"])
        self.assertEqual(save["with"]["path"],"openwrt/.ccache")
        self.assertEqual(save["with"]["key"],"cc-v2-failed-${{ steps.keys.outputs.ccache_key }}-${{ steps.keys.outputs.build_key }}-${{ github.run_id }}-a${{ github.run_attempt }}")
        self.assertNotIn("continue-on-error",by["Compile firmware"])
        self.assertNotIn("if",by["Organize firmware"])
        self.assertNotIn("if",by["Upload firmware to release"])
