-- Exercise the real injected adapter in an authentication/request fixture.
local adapter = assert(loadfile(arg[1]))
local fixture = {
	children = {
		admin = { satisfied = true, title = "Admin", children = {
			network = { satisfied = true, title = "Network", action = { type = "firstchild" }, order = 10, children = {
				interfaces = { satisfied = true, title = "Interfaces", action = { type = "view" }, wildcard = true },
			}},
			system = { satisfied = true, title = "System", action = { type = "view" }, order = 5 },
			blocked = { satisfied = false, title = "Private" },
			unknown = { title = "Not satisfied" },
			unlabelled = { satisfied = true },
			empty = { satisfied = true, title = "Empty", action = { type = "firstchild" }, children = {} },
		}},
		blocked = { satisfied = false, title = "Other private section" },
	}
}
local acl = { ["access-group"] = {} }
local native = {
	context = { authsession = "session", authacl = acl,
		path = { "admin", "network", "interfaces" }, request = {} },
	node = function() error("attempt to index global '__entries' (a nil value)") end,
	menu_json = function(a) assert(a == acl, "must pass caller ACL"); return fixture end
}
disp = native
assert(not pcall(native.node)) -- exact old failure
adapter()
assert(disp ~= native)
assert(native.node_childs == nil)
assert(disp.node("admin", "blocked") == nil)
assert(disp.node("admin", "unknown") == nil)
assert(disp.node("blocked") == nil)
assert(table.concat(disp.node_childs(disp.node("admin")), ",") == "system,network")
assert(disp.node("admin","network","interfaces").leaf)
assert(disp.context.dispatched.title == "Interfaces")
disp.node("admin")._menu_selected = true
assert(fixture.children.admin._menu_selected == nil)
disp = native
native.context.authsession = nil
native.menu_json = function() error("must not query menu when logged out") end
adapter()
assert(disp.node("admin") == nil)
assert(#disp.node_childs(nil) == 0)
assert(not disp.context.dispatched)
-- A userdata without __call must fail closed, never use unrestricted menu.
disp = native
native.context.authsession = "session"
native.menu_json = assert(io.tmpfile())
adapter()
assert(disp.node("admin") == nil)
assert(#disp.node_childs(nil) == 0)
native.menu_json:close()

disp = native
native.menu_json = function(a) assert(a == acl); error("menu unavailable") end
adapter()
assert(disp.node("admin") == nil)
assert(#disp.node_childs(nil) == 0)
local old = { node_childs = function() return {} end, node = function() return fixture end }
disp = old
adapter()
assert(disp == old, "legacy API must stay unchanged")
print("iFit modern ACL, login, menu and legacy adapter tests passed")
