"""Network-free fixtures exercise the actual x86 release state machine."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("publisher",ROOT/"compile_script/publish-release.py")
pub=importlib.util.module_from_spec(spec)
spec.loader.exec_module(pub)
TAG="2000.01.01-0000-r123456789-a1-immortalwrt"
SHA="a"*40
NAME="fixture release"
EXPECTED={"firmware.img.gz":(10,"a"*64),"sha256sums":(123,"b"*64),
          "firmware.qcow2":(20,"c"*64)}


class Fixture:
    def __init__(self, expected=None):
        self.expected = EXPECTED if expected is None else expected
        self.current=None
        self.rows=[]
        self.calls=[]
        self.transient_upload=0
        self.lost_upload=False
        self.create_lost=False
        self.create_unseen=False
        self.finalize_lost=False
        self.finalize_fails=False
        self.wrong_tag=False
        self.stop_upload=False

    def sleep(self, seconds):
        self.calls.append(("sleep",seconds))

    def discover(self, tag):
        self.calls.append(("discover",tag))
        return self.current

    def create(self, tag, sha, name):
        self.calls.append(("create",tag,sha,name))
        if not self.create_unseen:
            self.current={"id":101,"tag_name":tag,"target_commitish":sha,"name":name,
                          "draft":True,"prerelease":False,"immutable":False}
        if self.create_lost:
            raise pub.Temporary("connection interrupted")
        return self.current

    def release(self, rid):
        assert rid==101
        return self.current

    def tag_ref(self, tag):
        if self.wrong_tag:
            return {"ref":"refs/tags/"+tag,"object":{"type":"commit","sha":"b"*40}}
        if self.current and self.current["draft"] is False:
            return {"ref":"refs/tags/"+tag,"object":{"type":"commit","sha":SHA}}
        return None

    def assets(self, rid):
        assert rid==101
        return self.rows[:]

    def add(self, name, **edits):
        size,digest=self.expected[name]
        self.rows.append({"name":name,"size":size,"digest":"sha256:"+digest,"state":"uploaded",**edits})

    def upload(self,rid,path):
        assert rid==101 and self.current["draft"] is True
        name=path.name
        self.calls.append(("upload",name))
        if self.stop_upload:
            raise pub.Refusal("GitHub HTTP 403")
        if self.transient_upload:
            self.transient_upload-=1
            if self.lost_upload:
                self.add(name)
            raise pub.Temporary("GitHub HTTP 502")
        assert not any(a["name"]==name for a in self.rows)
        self.add(name)

    def finalize(self, rid):
        assert rid==101 and self.current["draft"] is True
        self.calls.append(("finalize",rid))
        if self.finalize_fails:
            raise pub.Temporary("GitHub HTTP 503")
        self.current["draft"]=False
        if self.finalize_lost:
            raise pub.Temporary("lost response")


class Publish(unittest.TestCase):
    def run_fixture(self, f):
        pub.publish(f,Path("/fixture"),EXPECTED,TAG,SHA,NAME)

    def ops(self,f,op):
        return [x for x in f.calls if x[0]==op]

    def draft(self,f):
        f.create(TAG,SHA,NAME)
        f.calls.clear()

    def test_clean_draft_then_exact_complete_publication(self):
        f=Fixture()
        self.run_fixture(f)
        self.assertEqual(len(self.ops(f,"create")),1)
        self.assertEqual(len(self.ops(f,"upload")),len(EXPECTED))
        self.assertEqual(len(self.ops(f,"finalize")),1)
        self.assertFalse(f.current["draft"])
        f.calls.clear()
        self.run_fixture(f)
        self.assertFalse(self.ops(f,"upload"))
        self.assertFalse(self.ops(f,"finalize"))

    def test_missing_one_asset_transient_retries_only_missing(self):
        for lost in (False,True):
            f=Fixture();self.draft(f)
            f.add("firmware.img.gz");f.add("sha256sums")
            f.transient_upload=1;f.lost_upload=lost
            self.run_fixture(f)
            self.assertEqual(self.ops(f,"upload"),[("upload","firmware.qcow2")]*(1 if lost else 2))
            self.assertEqual(len(self.ops(f,"finalize")),1)
            self.assertFalse(self.ops(f,"create"))

    def test_nontransient_or_exhausted_upload_stays_draft(self):
        for transient in (False,True):
            f=Fixture();self.draft(f)
            if transient:f.transient_upload=3
            else:f.stop_upload=True
            with self.assertRaises((pub.Refusal,pub.Temporary)):self.run_fixture(f)
            self.assertEqual(len(self.ops(f,"upload")),2 if transient else 1)
            self.assertFalse(self.ops(f,"finalize"))
            self.assertTrue(f.current["draft"])

    def test_wrong_assets_identity_duplicate_or_starter_fail_closed(self):
        for edits in ({"state":"starter"},{"size":0},{"digest":None},{"digest":"sha256:"+"d"*64}):
            f=Fixture();self.draft(f);f.add("firmware.qcow2",**edits)
            with self.assertRaises(pub.Refusal):self.run_fixture(f)
            self.assertFalse(self.ops(f,"upload"));self.assertFalse(self.ops(f,"finalize"))
        for key,value in (("target_commitish","b"*40),("tag_name","old-tag"),("immutable",True),
                           ("name","old"),("prerelease",True),("draft","unknown")):
            f=Fixture();self.draft(f);f.current[key]=value
            with self.assertRaises(pub.Refusal):self.run_fixture(f)
            self.assertFalse(self.ops(f,"upload"));self.assertFalse(self.ops(f,"finalize"))
        f=Fixture();self.draft(f);f.add("firmware.qcow2");f.add("firmware.qcow2")
        with self.assertRaises(pub.Refusal):self.run_fixture(f)
        f=Fixture();self.draft(f);f.rows.append({"name":"unknown.log"})
        with self.assertRaises(pub.Refusal):self.run_fixture(f)
        f=Fixture();self.draft(f);f.wrong_tag=True
        with self.assertRaises(pub.Refusal):self.run_fixture(f)
        self.assertFalse(self.ops(f,"upload"))
        f=Fixture();self.draft(f);del f.current["immutable"]
        with self.assertRaises(pub.Refusal):self.run_fixture(f)
        self.assertFalse(self.ops(f,"upload"))

    def test_create_response_loss_discover_or_refuse_never_duplicate(self):
        for unseen in (False,True):
            f=Fixture();f.create_lost=True;f.create_unseen=unseen
            if unseen:
                with self.assertRaises(pub.Refusal):self.run_fixture(f)
            else:self.run_fixture(f)
            self.assertEqual(len(self.ops(f,"create")),1)
            if unseen:self.assertFalse(self.ops(f,"upload"))

    def test_finalize_response_loss_rechecks_and_failure_is_bounded(self):
        f=Fixture();f.finalize_lost=True;self.run_fixture(f)
        self.assertEqual(len(self.ops(f,"finalize")),1)
        f=Fixture();f.finalize_fails=True
        with self.assertRaises(pub.Refusal):self.run_fixture(f)
        self.assertEqual(len(self.ops(f,"finalize")),2);self.assertTrue(f.current["draft"])

    def test_duplicate_discovery_and_exact_run_scope(self):
        api=pub.GitHub("owner/repo","fixture-token",sleep=lambda x:None)
        with patch.object(api,"pages",return_value=[{"tag_name":TAG},{"tag_name":TAG}]):
            with self.assertRaises(pub.Refusal):api.discover(TAG)
        env={"GITHUB_RUN_ID":"123456789","GITHUB_RUN_ATTEMPT":"1","GITHUB_SHA":SHA}
        with patch.dict(os.environ,env,clear=True),patch.object(sys,"argv",["publish","/fixture","immortalwrt",TAG.replace("-a1-","-a2-"),NAME]):
            with self.assertRaises(pub.Refusal):pub.main()

    def test_transport_streams_file_and_classifies_only_explicit_transient(self):
        api=pub.GitHub("owner/repo","fixture-token",sleep=lambda x:None)
        with self.assertRaises(pub.Refusal):api.request("DELETE","/releases/101")
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"fixture.qcow2";path.write_bytes(b"test file")
            def opener(req, timeout):
                self.assertEqual(req.get_method(),"POST")
                self.assertEqual(req.full_url,"https://uploads.github.com/repos/owner/repo/releases/101/assets?name=fixture.qcow2")
                self.assertEqual(req.get_header("Content-length"),str(path.stat().st_size))
                self.assertEqual(req.data.read(),path.read_bytes())
                return io.BytesIO(b'{"state":"uploaded"}')
            with patch.object(api.opener,"open",side_effect=opener):
                self.assertEqual(api.upload(101,path),{"state":"uploaded"})
            for code,exc in ((502,pub.Temporary),(429,pub.Temporary),(403,pub.Refusal),(422,pub.Refusal),(302,pub.Refusal)):
                err=urllib.error.HTTPError("https://api.github.com/",code,"secret fixture",{},io.BytesIO(b"secret response"))
                with patch.object(api.opener,"open",side_effect=err):
                    with self.assertRaises(exc) as caught:api.upload(101,path)
                    self.assertNotIn("secret",str(caught.exception))

    def test_actual_recovery_entrypoint_only_verified_regular_assets(self):
        with tempfile.TemporaryDirectory() as d:
            w=Path(d); folder=w/"firmware";folder.mkdir()
            prefix="immortalwrt-x86-64-generic"
            efi=prefix+"-squashfs-combined-efi.img.gz"
            base=folder/efi;base.write_bytes(b"image fixture")
            alias=folder/(prefix+"-alias.img.gz");alias.symlink_to(base.name)
            for n in ("config.buildinfo","feeds.buildinfo","version.buildinfo",prefix+".manifest"):
                (folder/n).write_text("fixture "+n)
            digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
            (folder/"profiles.json").write_text(json.dumps({"target":"x86/64","arch_packages":"x86_64",
                      "profiles":{"generic":{"image_prefix":prefix,"images":[{"name":efi,"type":"combined-efi",
                      "filesystem":"squashfs","sha256":digest(base),"size":base.stat().st_size}]}}}))
            (folder/"sha256sums").write_text("".join(digest(p)+" *"+p.name+"\n" for p in sorted(folder.iterdir())))
            output=w/"github-output";outside=w/"do-not-archive";outside.write_text("not a release asset")
            env={**os.environ,"GITHUB_OUTPUT":str(output)}
            # Exercise the publish CLI main with actual local manifest/hash
            # verification and an inert API, including the checksum file.
            expected=pub.local_inventory(folder,"immortalwrt")
            fake=Fixture(expected)
            publish_env={"GITHUB_RUN_ID":"123456789","GITHUB_RUN_ATTEMPT":"1",
                         "GITHUB_SHA":SHA,"GITHUB_REPOSITORY":"owner/repo","GH_TOKEN":"fixture-token"}
            with patch.dict(os.environ,publish_env,clear=True),patch.object(pub,"GitHub",return_value=fake),patch.object(sys,"argv",["publish",str(folder),"immortalwrt",TAG,NAME]):
                pub.main()
            self.assertFalse(fake.current["draft"])
            self.assertEqual({x["name"] for x in fake.rows},set(expected))
            cmd=[sys.executable,str(ROOT/"compile_script/publish-release.py"),"--prepare-recovery",str(folder),"immortalwrt"]
            subprocess.run(cmd,cwd=w,env=env,check=True)
            recovered=Path(output.read_text().strip().split("=",1)[1])
            self.assertEqual({p.name for p in recovered.iterdir()},{p.name for p in folder.iterdir()})
            for p in recovered.iterdir():
                self.assertFalse(p.is_symlink());self.assertEqual(p.read_bytes(),(folder/p.name).read_bytes())
            (folder/efi).write_bytes(b"tampered")
            self.assertNotEqual(subprocess.run(cmd,cwd=w,env=env,capture_output=True).returncode,0)


if __name__=="__main__": unittest.main()
