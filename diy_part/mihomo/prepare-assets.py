"""Package FCHomo's offline LuCI resources; never download build tools."""
import base64
import gzip
import hashlib
from pathlib import Path
import subprocess
import sys

src, build = map(Path, sys.argv[1:])
assets = build / 'htdocs/luci-static/resources'
view = assets / 'fchomo.js'
text = view.read_text()
doc = subprocess.check_output(['pandoc', '--from=gfm', '--to=html5',
                               str(src / 'docs/Ruleset-URI-Scheme.md')])
css = (src / 'docs/css/ClearnessDark.css').read_bytes()
html = b'<!DOCTYPE html><meta charset="utf-8"><style>' + css + b'</style><article>' + doc + b'</article>'
for marker, data in [('H4sIAAAAAAAAAyvKKS4pyElMTs3Iz0lJLQIA8fIyYQ8AAAA=', gzip.compress(html, mtime=0)),
                     ('c2hhcmstdGFpa28uZ2lm', (src / 'docs/img/shark-taiko.gif').read_bytes())]:
    if text.count("'" + marker + "'") != 1:
        raise SystemExit('FCHomo resource marker missing/duplicated: ' + marker)
    text = text.replace("'" + marker + "'", "'" + base64.b64encode(data).decode() + "'")
view.write_text(text)
dest = assets / 'fchomo/md5.js'
js = (src / 'md5-lite.min.js').read_bytes()
if hashlib.sha256(js).hexdigest() != '3b4dd2bf7fdc987d9964126fa872e2b485a397f34402a2c6e650bd09c8972938':
    raise SystemExit('FCHomo pinned JS checksum mismatch')
dest.unlink(missing_ok=True)  # Never write through the upstream submodule symlink.
dest.write_bytes(js)
(dest.parent / 'js-md5-LICENSE.txt').write_bytes((src / 'js-md5-LICENSE.txt').read_bytes())
