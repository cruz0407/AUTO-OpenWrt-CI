-- Every LuCI, firmware file, HTTP and sysupgrade interaction is mocked.
local fixture = dofile(arg[1])
local original, patched, policy_path = arg[2], arg[3], arg[4]
local policy = dofile(policy_path)
local repo = "cruz0407/AUTO-OpenWrt-CI"
local cfg, request, response, releases, platform, release_text, mounts, efi
local files, proofs, syscalls, image_size, image_hash, image_test_result
local install_epoch = 1798000000
local nonce_count = 0
local function copy(t)
    if type(t) ~= "table" then return t end
    local r = {}; for k,v in pairs(t) do r[k] = copy(v) end; return r
end
local function reset()
    cfg = {github_repo=repo, keep_config="1", fetch_timeout="15"}
    request, files, proofs, syscalls = {}, {}, {}, {}
    response = nil
    image_size, image_hash, image_test_result = 0, "", 0
    releases = {copy(fixture.releases.immortalwrt), copy(fixture.releases.lede)}
    platform = "lede"
    release_text = "DISTRIB_TARGET='x86/64'\n"
    mounts = "/dev/root /rom squashfs ro 0 0\noverlayfs:/overlay / overlay rw 0 0\n"
    efi = true
end
reset()
package.preload["luci.http"] = function() return {
    formvalue=function(k) return request[k] end, prepare_content=function() end,
    write_json=function(t) response=t end
} end
package.preload["luci.jsonc"] = function() return {
    parse=function(raw)
        if raw == "LIST" then return releases end
        if raw == "LATEST" then return releases[1] end
        return proofs[raw] or fixture.parsed[raw]
    end,
    stringify=function(t) local k="PROOF:"..t.fw_name; proofs[k]=copy(t);return k end
} end
package.preload["luci.i18n"] = function() return {translate=function(x) return x end} end
package.preload["luci.model.uci"] = function() return {cursor=function() return {
    get=function(_,c,s,k) if not k then return "ghfu" end; return cfg[k] end,
    set=function(_,c,s,k,v) cfg[k]=v end, delete=function(_,c,s,k) cfg[k]=nil end,
    section=function() end, commit=function() end
} end} end
package.preload["nixio.fs"] = function() return {
    readfile=function(path)
        if path=="/usr/share/ghfu/platform" then return platform end
        if path=="/etc/openwrt_release" then return release_text end
        if path=="/proc/mounts" then return mounts end
        return files[path]
    end,
    access=function(path) if path=="/sys/firmware/efi" then return efi end; return files[path]~=nil end,
    writefile=function(path,data) files[path]=data; return true end,
    unlink=function(path) local existed=files[path]~=nil;files[path]=nil;return existed end,
    stat=function(path) if path:match("^/tmp/ghfu_") and image_size>0 then return {size=image_size} end end
} end
package.preload["luci.util"] = function() return {shellquote=function(s) return "'"..s:gsub("'","'\\''").."'" end} end
package.preload["luci.sys"] = function() return {
    exec=function(cmd)
        if cmd:find("releases/latest",1,true) then return "LATEST" end
        if cmd:find("releases?per_page=",1,true) then return "LIST" end
        if cmd:match("^wget ") then
            for url, body in pairs(fixture.meta) do
                if cmd:find(url, 1, true) then return body end
            end
        end
        if cmd:match("^printf %%s ") then
            for body, digest in pairs(fixture.hashes) do
                if cmd:find(body, 1, true) then return digest end
            end
        end
        if cmd:match("^sha256sum /?") or cmd:match("^sha256sum '") then return image_hash end
        return ""
    end,
    call=function(cmd)
        syscalls[#syscalls+1]=cmd
        if cmd:match("^/sbin/sysupgrade %-T ") then return image_test_result end
        return 0
    end
} end
package.preload["luci.model.ghfu_policy"] = function() return policy end
local actual_open=io.open
io.open=function(path,mode)
    if path=="/etc/ghfu_flash_epoch" then return {read=function() return tostring(install_epoch) end, close=function() end} end
    if path=="/dev/urandom" then
        nonce_count=nonce_count+1
        return {read=function() return string.rep(string.char(nonce_count),16) end,close=function() end}
    end
    -- Never open the host's router-specific or upgrade paths.
    return nil
end
local function load_controller(path)
    dofile(path)
    return package.loaded["luci.controller.ghfu"]
end
local old=load_controller(original)
request={repo=repo}; old.action_status()
assert(response.ok and response.latest.tag_name:match("immortalwrt$"), "old defect must reproduce")
print("OLD: LEDE status incorrectly offers repository-wide ImmortalWrt latest")
local c=load_controller(patched)
local function status()
    response=nil; request={repo=cfg.github_repo}; c.action_status();return response
end
local function expect_status(target)
    local r=status(); assert(r.ok, r.msg)
    assert(r.latest.tag_name:match(target.."$"))
    assert(#r.latest.assets==1)
    assert(r.latest.assets[1].name:match("combined%-efi%.img%.gz$"))
    return r
end
local r=expect_status("lede")
assert(r.has_new)
local selected=r.latest.assets[1]
assert(selected.name=="openwrt-x86-64-generic-squashfs-combined-efi.img.gz")
platform="immortalwrt"
expect_status("immortalwrt")
releases={releases[2],releases[1]}
expect_status("immortalwrt")
platform="lede"; expect_status("lede")
install_epoch=2000000000; assert(not expect_status("lede").has_new);install_epoch=1798000000
print("PASS: real GitHub releases, both orderings, exact local platform and current/new epoch")
reset()
platform="immortalwrt"; mounts="/dev/root / ext4 rw 0 0\n"
local ext=expect_status("immortalwrt")
assert(ext.latest.assets[1].name:match("ext4%-combined%-efi"))
efi=false
local bios=status();assert(bios.ok and bios.latest.assets[1].name:match("ext4%-combined%.img%.gz$"))
platform="lede";assert(not status().ok)
platform="";assert(not status().ok)
reset();release_text="DISTRIB_TARGET='ramips/mt7621'";assert(not status().ok)
reset();mounts="unknown";assert(not status().ok)
print("PASS: ext4/EFI/BIOS classification, unknown target/marker/rootfs fail closed")
reset()
-- The right newest release must not fall back if uploading or incomplete.
local partial=copy(releases[2]);partial.published_at="2026-12-25T00:00:00Z"
partial.tag_name="2026.12.25-0000-lede";partial.assets={}
releases={releases[1],partial,releases[2]};assert(not status().ok)
reset(); releases={releases[1]};assert(not status().ok)
reset();table.remove(releases[2].assets,1);assert(not status().ok)
reset();releases[2].assets[1].digest=nil;assert(not status().ok)
reset();releases[2].assets[1].state="new";assert(not status().ok)
reset();releases[2].assets[1].browser_download_url="https://malicious.invalid/a";assert(not status().ok)
reset();cfg.github_repo="owner/fork?per_page=1";assert(not status().ok)
print("PASS: missing platform/newest partial, missing/checksum state, arbitrary URL, invalid repo")
reset()
-- Explicitly saved custom repositories retain the same policy; they may not
-- substitute another platform, a rootfs-only file, or malformed metadata.
local custom = "owner/fork"
for _, rr in ipairs(releases) do
    for _, aa in ipairs(rr.assets) do
        local old_url = aa.browser_download_url
        aa.browser_download_url = old_url:gsub("cruz0407/AUTO%-OpenWrt%-CI", custom)
        if fixture.meta[old_url] then fixture.meta[aa.browser_download_url] = fixture.meta[old_url] end
    end
end
cfg.github_repo=custom
assert(expect_status("lede").repo==custom)
releases={releases[1]};assert(not status().ok)
reset()
local sha_asset
for _, aa in ipairs(releases[2].assets) do if aa.name=="sha256sums" then sha_asset=aa end end
local body=fixture.meta[sha_asset.browser_download_url]
fixture.meta[sha_asset.browser_download_url]=body.."tampered"
assert(not status().ok)
fixture.meta[sha_asset.browser_download_url]=body
reset()
local prof
for _, aa in ipairs(releases[2].assets) do if aa.name=="profiles.json" then prof=aa end end
local raw=fixture.meta[prof.browser_download_url]
local original_target=fixture.parsed[raw].target
fixture.parsed[raw].target="wrong/target"
assert(not status().ok)
fixture.parsed[raw].target=original_target
print("PASS: explicit custom fork keeps identical platform policy, tampered metadata and wrong profile target rejected")
reset();local rs=expect_status("lede")
local a=rs.latest.assets[1]
local function download(overrides)
    request={repo=repo,selected_release=rs.latest.release_name.." / "..a.name,
        keep_config="1",asset_name=a.name,asset_url=a.url,asset_size=tostring(a.size),asset_digest=a.sha256}
    for k,v in pairs(overrides or {}) do request[k]=v end
    response=nil; c.action_download(); return response
end
assert(not download({asset_name="openwrt-x86-64-generic-squashfs-rootfs.img.gz"}).ok)
assert(not download({asset_url="https://example.invalid/fake.img.gz"}).ok)
assert(not download({asset_digest=string.rep("a",64)}).ok)
assert(not download({asset_size="123"}).ok)
assert(not download({repo="owner/unsaved"}).ok)
assert(#syscalls==0)
assert(download({selected_release=a.name}).ok) -- legacy filename saved by prior UI
assert(#syscalls==1 and syscalls[1]:match("^sh %-c "))
assert(syscalls[1]:find(".part",1,true))
local proof, proof_name
for path,x in pairs(files) do
    if path:match("^/tmp/ghfu%-proof%-") then proof=proofs[x];proof_name=path end
end
assert(proof and proof.name==a.name)
local function upgrade(overrides)
    request={confirmed="1",fw_name=proof.fw_name,keep_config="1"}
    for k,v in pairs(overrides or {}) do request[k]=v end
    response=nil;c.action_upgrade();return response
end
assert(not upgrade({confirmed="0"}).ok)
assert(not upgrade({fw_name=a.name}).ok)
assert(not upgrade({keep_config="0"}).ok)
assert(not upgrade({}).ok) -- missing/incomplete downloaded file
image_size=a.size; image_hash=string.rep("b",64)
assert(not upgrade({}).ok)
image_hash=a.sha256
image_test_result=1
assert(not upgrade({}).ok and #syscalls==2)
image_test_result=0
-- Same name, different release asset no longer validates.
releases[2].assets[1].digest=string.rep("c",64)
assert(not upgrade({}).ok and #syscalls==2)
releases[2]=copy(fixture.releases.lede)
assert(upgrade({}).ok and #syscalls==4)
assert(syscalls[3]:match("^/sbin/sysupgrade %-T ") and syscalls[4]:find("/sbin/sysupgrade",1,true))
assert(not upgrade({}).ok and #syscalls==4 and not files[proof_name])
print("PASS: real controller download/upgrade endpoints reject bypass, wrong/partial file, digest, native test failure, stale release and replay; successful commands intercepted, never executed")
io.open=actual_open
