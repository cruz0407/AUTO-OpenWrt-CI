-- Downstream policy for AUTO-OpenWrt-CI x86/64 combined disk images.
local M = {}

function M.valid_repo(repo)
    return type(repo) == "string" and repo:match("^[%w_.%-]+/[%w_.%-]+$") ~= nil
        and not repo:match("^%.") and not repo:match("/%.")
end

local function hex(s)
    return type(s) == "string" and #s == 64 and s:match("^[a-f0-9]+$") ~= nil
end

function M.device(platform, release, mounts, efi)
    platform = (platform or ""):match("^([%w]+)%s*$")
    if platform ~= "lede" and platform ~= "immortalwrt" then
        return nil, "Missing or invalid firmware platform marker"
    end
    if not (release or ""):match("DISTRIB_TARGET=['\"]x86/64['\"]") then
        return nil, "Unsupported firmware target"
    end
    local root, rom
    for line in (mounts or ""):gmatch("[^\n]+") do
        local point, kind = line:match("^%S+%s+(%S+)%s+(%S+)")
        if point == "/" then root = kind end
        if point == "/rom" then rom = kind end
    end
    local filesystem
    if rom == "squashfs" or root == "squashfs" then filesystem = "squashfs"
    elseif root == "ext4" and not rom then filesystem = "ext4" end
    if not filesystem then return nil, "Unable to determine installed root filesystem" end
    local prefix = (platform == "lede" and "openwrt" or "immortalwrt") .. "-x86-64-generic"
    local image_type = efi and "combined-efi" or "combined"
    return {platform = platform, prefix = prefix, filesystem = filesystem, image_type = image_type,
            filename = prefix .. "-" .. filesystem .. "-" .. image_type .. ".img.gz"}
end

local function tag_matches(tag, platform)
    return type(tag) == "string" and tag:match("^[%w_.%-]+$") ~= nil
        and tag:sub(-#platform - 1) == "-" .. platform
end

local function uploaded_asset(asset, repo, tag)
    if type(asset) ~= "table" then return nil end
    local name, url, size = asset.name, asset.browser_download_url, tonumber(asset.size)
    local digest = type(asset.digest) == "string" and asset.digest:match("^sha256:([a-f0-9]+)$")
    if type(name) ~= "string" or not name:match("^[%w_.%-]+$") or not size or size < 1
        or size ~= math.floor(size) or not hex(digest) or asset.state ~= "uploaded" then return nil end
    if type(url) ~= "string" then return nil end
    local urlrepo, rest = url:match("^https://github%.com/([%w_.%-]+/[%w_.%-]+)(/releases/download/.+)$")
    if not urlrepo or urlrepo:lower() ~= repo:lower() or rest ~= "/releases/download/" .. tag .. "/" .. name then
        return nil
    end
    return {name = name, url = url, size = size, sha256 = digest}
end

-- getmeta returns the exact small asset body only after verifying its API digest
-- and byte size. parse_json is LuCI's real JSON parser in production.
function M.select(repo, dev, releases, getmeta, parse_json)
    if not M.valid_repo(repo) or type(releases) ~= "table" then
        return nil, "Invalid GitHub repository or release response"
    end
    local latest
    for _, release in ipairs(releases) do
        local published = type(release) == "table" and release.published_at
        if type(release) == "table" and release.draft == false and release.prerelease == false and tag_matches(release.tag_name, dev.platform)
            and type(published) == "string" and published:match("^%d%d%d%d%-%d%d%-%d%dT%d%d:%d%d:%d%dZ$") then
            if not latest or published > latest.published_at then latest = release end
        end
    end
    if not latest then return nil, "No stable release for this firmware platform" end
    local function incomplete(reason) return nil, "Matching release is incomplete or incompatible: " .. reason end
    local assets = {}
    if type(latest.assets) ~= "table" then return incomplete("invalid asset list") end
    for _, raw in ipairs(latest.assets) do
        local asset = uploaded_asset(raw, repo, latest.tag_name)
        if not asset or assets[asset.name] then return incomplete("invalid or duplicate asset metadata") end
        assets[asset.name] = asset
    end
    for _, name in ipairs({"sha256sums", "profiles.json", "config.buildinfo", "feeds.buildinfo",
                           "version.buildinfo", dev.prefix .. ".manifest", dev.filename}) do
        if not assets[name] then return incomplete(name) end
    end
    -- Check all output files named by the producer's checksum list, not merely
    -- a matching filename/tag or a nonempty/previous-release asset count.
    local sums = getmeta(assets.sha256sums)
    if not sums then return incomplete("sha256sums cannot be verified") end
    local checked = {}
    for line in sums:gmatch("[^\r\n]+") do
        local digest, name = line:match("^([a-f0-9]+)%s+%*?([%w_.%-]+)$")
        if not hex(digest) or not assets[name] or checked[name] or assets[name].sha256 ~= digest then
            return incomplete("checksum inventory mismatch")
        end
        checked[name] = true
    end
    for name in pairs(assets) do
        if name ~= "sha256sums" and not checked[name] then return incomplete("unlisted asset " .. name) end
    end
    local raw_profile = getmeta(assets["profiles.json"])
    local profile = raw_profile and parse_json(raw_profile)
    local generic = type(profile) == "table" and type(profile.profiles) == "table" and profile.profiles.generic
    if type(generic) ~= "table" or profile.target ~= "x86/64" or profile.arch_packages ~= "x86_64"
        or generic.image_prefix ~= dev.prefix then return incomplete("target/profile mismatch") end
    local matches = 0
    if type(generic.images) ~= "table" then return incomplete("invalid image list") end
    for _, image in ipairs(generic.images) do
        if type(image) == "table" and image.name == dev.filename then
            if image.filesystem ~= dev.filesystem or image.type ~= dev.image_type
                or image.sha256 ~= assets[dev.filename].sha256
                or (image.size ~= nil and tonumber(image.size) ~= assets[dev.filename].size) then
                return incomplete("combined image profile mismatch")
            end
            matches = matches + 1
        end
    end
    if matches ~= 1 then return incomplete("combined image missing/ambiguous") end
    return {tag_name = latest.tag_name, release_name = type(latest.name) == "string" and latest.name or latest.tag_name,
            published_at = latest.published_at,
            html_url = "https://github.com/" .. repo .. "/releases/tag/" .. latest.tag_name,
            assets = {assets[dev.filename]}}
end

function M.same_asset(asset, name, url, size, digest)
    return asset and asset.name == name and asset.url == url and asset.size == tonumber(size)
        and asset.sha256 == digest
end

return M
