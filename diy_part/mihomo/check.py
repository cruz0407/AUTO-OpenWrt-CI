"""Fail CI if defconfig or the image manifest silently drops required packages."""
from pathlib import Path
import sys

required = {'clashoo', 'luci-app-clashoo', 'luci-app-fchomo', 'mihomo', 'nikki', 'luci-app-nikki',
            'luci-i18n-clashoo-zh-cn', 'luci-i18n-fchomo-zh-cn'}
if sys.argv[1] == 'config':
    lines = Path('.config').read_text().splitlines()
    names = {s[len('CONFIG_PACKAGE_'):-2] for s in lines if s.startswith('CONFIG_PACKAGE_') and s.endswith('=y')}
    def check(n):
        missing = required - n
        if missing or 'luci-app-openclash' in n:
            raise SystemExit(f'Missing: {sorted(missing)}; OpenClash present: {"luci-app-openclash" in n}')
    check(names)
elif sys.argv[1] == 'image':
    manifests = list(Path('bin/targets/x86/64').glob('*.manifest'))
    if not manifests:
        raise SystemExit('No x86/64 image manifest')
    for manifest in manifests:
        names = {line.split()[0] for line in manifest.read_text().splitlines() if line.strip()}
        if required - names or 'luci-app-openclash' in names:
            raise SystemExit(f'{manifest}: missing {sorted(required - names)}, OpenClash present: {"luci-app-openclash" in names}')
else:
    raise SystemExit('usage: check.py config|image')
