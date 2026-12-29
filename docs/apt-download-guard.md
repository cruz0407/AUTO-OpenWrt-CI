# Bound x86 runner APT acquisitions without interrupting dpkg

Observed on the official Ubuntu 22.04 runner image `20261213.390`:

* #69 (run 52349098956 attempt 1, ImmortalWrt job 161911899054):
  index 31.7 MB / 4 s; upgrades 356 MB / 59m18s; dependencies 492 MB / 89m33s.
* #69 attempt 2 (job 162121478820), same image and archive sizes:
  356 MB / 16 s; 492 MB / 17 s.
* #72 (run 52433116031, ImmortalWrt job 162197463682):
  492 MB dependencies / 124m08s (66.0 KB/s), all 275 package requests
  from `http://azure.archive.ubuntu.com/ubuntu`. The job succeeded.

GitHub's [runner mirror configuration at that image tag](https://github.com/actions/runner-images/blob/ubuntu22/20261213.390/images/ubuntu/scripts/build/configure-apt-sources.sh)
writes a 144-byte mirror list with Azure HTTP priority 1 and two official
HTTPS mirrors at priorities 2 and 3. Its [APT configuration](https://github.com/actions/runner-images/blob/ubuntu22/20261213.390/images/ubuntu/scripts/build/configure-apt.sh)
sets one retry and 15-second data/connection inactivity limits. An active but
extremely slow transfer can continue despite those limits ([tracked upstream](https://github.com/actions/runner-images/issues/14823)).

The x86 setup now uses the original dependency file and full-upgrade:
`apt-get --error-on=any update` (5 minutes), then each package acquisition
using `--download-only -y` (15 minutes) followed by the matching
`--no-download -y` transaction. The transaction itself is not wrapped in a
timeout and is never automatically retried. No insecure-authentication,
ignore-missing, or package-holding options are used.

Only exit 124 from GNU timeout **and** an observed Azure APT Get line permits
a single switch per setup. The exact known 144-byte list, including official
archive and security alternatives, must match before replacing it atomically
with those same HTTPS lines. Affected package downloads retry once after
strict authenticated index refresh; already downloaded archives are retained
and APT checks them as normal. An unfamiliar list, signature or integrity
failure, a non-timeout failure, exit 137, or failed retry aborts visibly. All
APT suite, keyring, third-party source and security-update settings remain
unchanged. The R66S workflow is untouched.

The job still uses the existing dpkg/host toolchain fingerprint after setup.
This guards against a slow download wasting hours; it cannot promise that a
different official mirror will always be fast or that a runner's real
package installation will never stall.

Unit tests exercise healthy acquisition, the exact fallback, unknown mirror
and link refusal, single-use retry, signature/ordinary failure, no second
retry, actual GNU timeout on continuously trickling output, package-list
preservation, and installation failure. A native Ubuntu Jammy smoke should
verify download-only leaves dpkg status unchanged and the matching
no-download commands actually install only authenticated cached packages.

Local verification used the official Ubuntu Base 22.04 amd64 archive (APT
2.4.5, SHA-256 `df6fe77cee11bd216ac532f0ee082bdc4da3c0cc1f1d9cb20f3f743196bc4b07`)
in a user-namespace chroot. HTTPS InRelease and package indexes verified with
Ubuntu's archive keyring. Native full-upgrade download-only retrieved 65
upgrades (23.8 MB) without changing dpkg's status checksum. Corresponding
no-download installation began from the cached packages and updated APT
itself, but the one-UID test namespace refused a non-root package file group
ownership; a complete full-upgrade therefore remains unverified in this
fixture. A separate clean Jammy fixture refused a missing-archive
no-download installation (exit 100); download-only left dpkg status unchanged;
no-download then successfully installed the actual Ubuntu `zstd` package
(1.4.8+dfsg-3build1), `apt-get check` succeeded, and an unsigned local repo
was refused (exit 100). The test namespace alone required
`APT::Sandbox::User=root` because it could not map the `_apt` account.
The production helper does not change APT sandboxing.
