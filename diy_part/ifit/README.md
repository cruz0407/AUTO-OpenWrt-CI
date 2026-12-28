# iFit modern LuCI compatibility and factory theme choice

The Kenzo iFit 2.0.0 templates expect the pre-ucode Lua dispatcher tree. In the modern dispatcher, `node()` is a controller-registration helper and `__entries` is cleared after registration; rendering a page with that API fails. Both device families and both source distributions use the same downstream iFit recipe.

Part3 now adapts only iFit templates. It uses the native authenticated ACL-filtered menu JSON, excludes unsatisfied nodes, and maps children into an isolated view-local format without modifying the shared dispatcher. Login pages do not query or render the authenticated menu. The older dispatcher API is left unchanged. The login form explicitly uses POST and its theme-local header rather than overwriting a shared header.

Fresh firmware packages the base LuCI config with Argon as the default. Installed third-party themes register their existing names without overwriting the selected media URL. A retained `/etc/config/luci` remains authoritative on sysupgrade. All themes remain selectable. Unrecognized upstream templates or theme default writers fail the build rather than silently applying an assumed fix.

Tests: `python3 -m unittest discover -s diy_part/ifit -p test_setup.py`; Lua fixture: `texlua diy_part/ifit/test_adapter.lua diy_part/ifit/adapter.lua`. Host fixture checks ACL, absent authentication, ordered menus and old API behavior. A live router render and login are not established by these tests.
