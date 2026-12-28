-- iFit's legacy Lua menu renderer expects node()/node_childs() and "nodes".
-- Modern LuCI exposes the dispatcher menu tree through menu_json()/children.
-- Convert a request-local, ACL-filtered tree, never change global dispatcher.
local menu_kind = type(disp.menu_json)
-- The real ucode Lua bridge exposes callable functions as userdata, not
-- Lua functions. Do not call without the authenticated ACL.
if disp.node_childs == nil and (menu_kind == "function" or menu_kind == "userdata") then
	local native = disp
	local ctx = native.context
	local function convert(entry)
		local old = {
			title = entry.title,
			order = entry.order,
			leaf = entry.wildcard == true,
			action = entry.action,
			firstchild_ineligible = entry.firstchild_ineligible,
			nodes = {},
		}
		for name, child in pairs(entry.children or {}) do
			if type(child) == "table" and child.satisfied == true then
				old.nodes[name] = convert(child)
			end
		end
		return old
	end
	local tree = { nodes = {} }
	if ctx.authsession and type(ctx.authacl) == "table" and type(ctx.authacl["access-group"]) == "table" then
		local ok, menu = pcall(native.menu_json, ctx.authacl)
		if ok and type(menu) == "table" then
			tree = convert(menu)
		end
	end
	local function node(...)
		local current = tree
		for _, name in ipairs({...}) do
			current = current.nodes[name]
			if not current then
				return nil
			end
		end
		return current
	end
	local function eligible(entry, resolving_firstchild)
		if type(entry.title) ~= "string" or entry.title == "" then return false end
		if type(entry.action) ~= "table" then return false end
		if entry.action.type ~= "firstchild" then return not resolving_firstchild or not entry.firstchild_ineligible end
		for _, child in pairs(entry.nodes) do
			if eligible(child, true) then return true end
		end
		return false
	end
	local function node_childs(entry)
		local names = {}
		for name, child in pairs(entry and entry.nodes or {}) do
			if eligible(child) then
				names[#names + 1] = name
			end
		end
		table.sort(names, function(a, b)
			local ao, bo = entry.nodes[a].order or 1000, entry.nodes[b].order or 1000
			if ao == bo then return a < b end
			return ao < bo
		end)
		return names
	end
	local path = ctx.path or {}
	local request = ctx.request or path
	local current = node((unpack or table.unpack)(path))
	-- Login pages need no menu. An unresolved title-less root is not a page.
	local local_context = setmetatable({
		path = path,
		request = request,
		dispatched = current and current.title and current or false,
	}, { __index = ctx })
	disp = setmetatable({
		node = node,
		node_childs = node_childs,
		context = local_context,
	}, { __index = native })
end
