"""Guard the actual workflow ordering and triggers (lightweight YAML contract)."""
from pathlib import Path
import re
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[1]
WF=ROOT/".github/workflows/build-multi-platform.yml"


class Contract(unittest.TestCase):
    def test_build_entry(self):
        w=yaml.load(WF.read_text(),Loader=yaml.BaseLoader)
        self.assertEqual(w["on"]["schedule"],[{"cron":"17 19 * * *"}])
        self.assertIn("workflow_dispatch",w["on"])
        self.assertEqual(w["on"]["push"],{"branches":["master"]})
        matrix=w["jobs"]["generate-matrix"]
        self.assertEqual(matrix["steps"][0]["with"]["fetch-depth"],"0")
        self.assertIn("has_work",matrix["outputs"])
        build=w["jobs"]["build"]
        self.assertIn("has_work",build["if"])
        steps=build["steps"]
        names=[s["name"] for s in steps]
        required=["Validate image package selection before building","Fetch upstream tool and toolchain sources",
                  "Fingerprint actual base source downloads","Download packages","Fingerprint complete source downloads",
                  "Identify compatible build and compiler caches","Stabilize verified source timestamps for OpenWrt prepared stamps",
                  "Restore verified build cache in isolation","Restore compiler objects","Initialize compiler cache counters",
                  "Compile tools & toolchain (base)","Preserve successful base before firmware build",
                  "Compile firmware","Report compiler hits, misses and size","Organize firmware","Save compiler objects after success",
                  "Generate release tag","Upload firmware to release",
                  "Prepare recovery assets after failed publication","Preserve verified firmware for publication recovery",
                  "Save validated build outputs for the next build"]
        self.assertEqual([n for n in names if n in required],required)
        byname={s["name"]:s for s in steps}
        rel=byname["Upload firmware to release"]
        self.assertNotIn("continue-on-error",rel)
        self.assertEqual(rel["env"]["GH_TOKEN"],"${{ github.token }}")
        self.assertTrue(rel["env"]["RELEASE_TAG"].endswith("-${{ matrix.value.PLATFORM }}"))
        self.assertIn("publish-release.py",rel["run"])
        recovery=byname["Prepare recovery assets after failed publication"]
        self.assertIn("failure() && !cancelled()",recovery["if"])
        self.assertIn("steps.organize.outcome == 'success'",recovery["if"])
        self.assertIn("steps.publish.outcome == 'failure'",recovery["if"])
        self.assertIn("--prepare-recovery",recovery["run"])
        artifact=byname["Preserve verified firmware for publication recovery"]
        self.assertEqual(artifact["if"],"failure() && !cancelled() && steps.recovery.outcome == 'success'")
        self.assertEqual(artifact["with"]["path"],"${{ steps.recovery.outputs.path }}/*")
        self.assertEqual(artifact["with"]["retention-days"],"3")
        self.assertEqual(artifact["with"]["compression-level"],"0")
        self.assertEqual(artifact["continue-on-error"],"true")
        save=byname["Save compiler objects after success"]
        self.assertIn("success()",save["if"])
        self.assertEqual(save["with"]["path"],"openwrt/.ccache")
        self.assertNotIn("publish",save["if"])
        self.assertIn("GITHUB_RUN_ID",byname["Generate release tag"]["run"])
        self.assertIn("GITHUB_RUN_ATTEMPT",byname["Generate release tag"]["run"])
        self.assertIn("release-check.py",byname["Organize firmware"]["run"])
        self.assertIn("package-preflight.py manifest",byname["Organize firmware"]["run"])
        self.assertNotIn("continue-on-error",byname["Restore verified build cache in isolation"])
        self.assertIn("success()",byname["Save validated build outputs for the next build"]["if"])
        for n in ["Compile tools & toolchain (base)","Compile firmware"]:
            # Both the parallel build and single-thread fallback must override
            # upstream LEDE's default compiler-version-only identity.
            for m in re.findall(r"\bmake\s+([^\n|]+)",byname[n]["run"]):
                self.assertIn("CCACHE_COMPILERCHECK=content",m)
        self.assertNotIn(":latest",WF.read_text())
