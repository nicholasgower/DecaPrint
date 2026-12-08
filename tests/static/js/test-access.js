QUnit.module("AccessViewModel", {
    beforeEach: function () {
        const registration = OCTOPRINT_VIEWMODELS.find(
            (entry) =>
                (entry.construct && entry.construct.name === "AccessViewModel") ||
                (Array.isArray(entry) && entry[0].name === "AccessViewModel")
        );
        this.construct = registration.construct || registration[0];

        this.isAdmin = true;
        this.credentialsSeen = true;
        this.addedUsers = [];
        this.updatedUsers = [];
        this.deletedUsers = [];
        this.addedGroups = [];
        this.updatedGroups = [];
        this.deletedGroups = [];
        this.groupsResponse = {groups: groupFixtures()};
        this.usersResponse = {
            users: [
                {
                    name: "admin",
                    active: true,
                    groups: ["admins"],
                    permissions: [],
                    apikey: "admin-key"
                },
                {
                    name: "bob",
                    active: true,
                    groups: ["users"],
                    permissions: [],
                    apikey: undefined
                }
            ]
        };

        window.OctoPrint = {
            InvalidArgumentError: class InvalidArgumentError extends Error {},
            access: {
                users: {
                    list: () => $.Deferred().resolve(this.usersResponse).promise(),
                    get: (name) => {
                        const user = this.usersResponse.users.find(
                            (u) => u.name === name
                        );
                        return $.Deferred().resolve(user).promise();
                    },
                    add: (user) => {
                        this.addedUsers.push(user);
                        return $.Deferred().resolve(this.usersResponse).promise();
                    },
                    update: (name, active, permissions, groups) => {
                        this.updatedUsers.push({name, active, permissions, groups});
                        return $.Deferred().resolve(this.usersResponse).promise();
                    },
                    delete: (name) => {
                        this.deletedUsers.push(name);
                        return $.Deferred().resolve(this.usersResponse).promise();
                    },
                    changePassword: () => $.Deferred().resolve().promise(),
                    generateApiKey: () =>
                        $.Deferred().resolve({apikey: "new-key"}).promise(),
                    resetApiKey: () => $.Deferred().resolve().promise()
                },
                groups: {
                    list: () => $.Deferred().resolve(this.groupsResponse).promise(),
                    add: (group) => {
                        this.addedGroups.push(group);
                        return $.Deferred().resolve(this.groupsResponse).promise();
                    },
                    update: (group) => {
                        this.updatedGroups.push(group);
                        return $.Deferred().resolve(this.groupsResponse).promise();
                    },
                    delete: (key) => {
                        this.deletedGroups.push(key);
                        return $.Deferred().resolve(this.groupsResponse).promise();
                    }
                }
            }
        };

        this.loginState = {
            username: () => "admin",
            hasPermission: () => this.isAdmin,
            checkCredentialsSeen: () => this.credentialsSeen,
            reauthenticateIfNecessary: (callback) => {
                callback();
                return $.Deferred().resolve().promise();
            }
        };

        this.vm = new this.construct([this.loginState]);
        this.vm.onStartup();
        this.vm.onServerConnect();
        this.vm.users.userEditorDialog = {modal: () => {}};
        this.vm.users.changePasswordDialog = {modal: () => {}};
        this.vm.groups.groupEditorDialog = {modal: () => {}};
        this.vm.users.fromResponse(this.usersResponse);
        this.vm.groups.fromResponse(this.groupsResponse);
    }
});

function groupFixtures() {
    return [
        {
            key: "admins",
            name: "Admins",
            description: "",
            default: false,
            removable: false,
            changeable: true,
            toggleable: true,
            permissions: [],
            subgroups: []
        },
        {
            key: "users",
            name: "Users",
            description: "",
            default: true,
            removable: false,
            changeable: true,
            toggleable: true,
            permissions: [],
            subgroups: []
        },
        {
            key: "guests",
            name: "Guests",
            description: "",
            default: true,
            removable: false,
            changeable: true,
            toggleable: true,
            permissions: [],
            subgroups: []
        },
        {
            key: "power",
            name: "Power",
            description: "",
            default: false,
            removable: true,
            changeable: true,
            toggleable: true,
            permissions: [],
            subgroups: []
        }
    ];
}

function vm(context) {
    return context.vm;
}

QUnit.test("permissions are registered from the server list", function (assert) {
    vm(this).permissions.initialize();

    assert.deepEqual(vm(this).permissions.STATUS, [{method: "role", value: ["status"]}]);
    assert.strictEqual(vm(this).permissions.lookup.CONNECTION.name, "Connection");
    assert.deepEqual(
        vm(this)
            .permissions.permissionList()
            .map((permission) => permission.key),
        ["ADMIN", "CONNECTION", "FILES_LIST", "STATUS", "PLUGIN_X"]
    );
});

QUnit.test("the user editor switches between add and edit mode", function (assert) {
    vm(this).users.currentUser(undefined);
    assert.strictEqual(vm(this).users.editor.header(), "Add user");
    assert.ok(vm(this).users.editor.new());
    assert.deepEqual(
        vm(this).users.editor.groups(),
        ["users", "guests"],
        "the default groups are preselected"
    );

    vm(this).users.currentUser({
        name: "bob",
        active: true,
        groups: ["users"],
        permissions: ["STATUS"],
        apikey: "bob-key"
    });
    assert.notOk(vm(this).users.editor.new());
    assert.strictEqual(vm(this).users.editor.header(), 'Edit user "bob"');
    assert.deepEqual(vm(this).users.editor.permissions(), ["STATUS"]);
    assert.strictEqual(vm(this).users.editor.apikey(), "bob-key");
});

QUnit.test(
    "user editor validity needs a name and a matching password",
    function (assert) {
        const editor = vm(this).users.editor;
        vm(this).users.currentUser(undefined);

        editor.name("carol");
        editor.password("secret");
        editor.repeatedPassword("secret");
        assert.ok(editor.valid());

        editor.repeatedPassword("other");
        assert.ok(editor.passwordMismatch());
        assert.notOk(editor.valid());

        vm(this).users.currentUser({
            name: "carol",
            active: true,
            groups: [],
            permissions: []
        });
        assert.ok(editor.valid(), "an existing user does not need a new password");

        editor.name(" carol ");
        assert.notOk(editor.validUsername());
        assert.notOk(editor.valid());
    }
);

QUnit.test("permissions and groups toggle on and off", function (assert) {
    const editor = vm(this).users.editor;
    editor.permissions([]);
    editor.groups([]);

    editor.togglePermission("STATUS");
    assert.ok(editor.permissionSelected("STATUS"));
    editor.togglePermission("STATUS");
    assert.notOk(editor.permissionSelected("STATUS"));

    editor.toggleGroup("users");
    assert.ok(editor.groupSelected("users"));
    editor.toggleGroup("users");
    assert.notOk(editor.groupSelected("users"));
});

QUnit.test("the own account cannot be deleted", function (assert) {
    assert.ok(vm(this).users.isUserMyself({name: "admin"}));
    assert.notOk(vm(this).users.isUserMyself({name: "bob"}));
    assert.notOk(vm(this).users.isDeleteUserEnabled({name: "admin"}));
    assert.ok(vm(this).users.isDeleteUserEnabled({name: "bob"}));
    assert.strictEqual(
        vm(this).users.deleteUserTooltip({name: "admin"}),
        "You cannot delete your own account"
    );
});

QUnit.test("deleting the own account is refused", function (assert) {
    let rejected = false;

    vm(this)
        .users.confirmRemoveUser({name: "admin"})
        .fail(() => (rejected = true));

    assert.ok(rejected);
    assert.strictEqual(this.deletedUsers.length, 0);
});

QUnit.test("adding a user submits the editor state", function (assert) {
    const editor = vm(this).users.editor;
    vm(this).users.currentUser(undefined);
    editor.name("carol");
    editor.password("secret");
    editor.repeatedPassword("secret");
    editor.groups(["users"]);
    editor.permissions(["CONNECTION"]);
    editor.active(true);

    vm(this).users.confirmAddUser();

    assert.deepEqual(this.addedUsers[0], {
        name: "carol",
        password: "secret",
        groups: ["users"],
        permissions: ["CONNECTION"],
        active: true
    });
    assert.strictEqual(vm(this).users.currentUser(), undefined);
});

QUnit.test("editing a user submits active, groups and permissions", function (assert) {
    vm(this).users.currentUser({
        name: "bob",
        active: true,
        groups: ["users"],
        permissions: []
    });

    vm(this).users.editor.active(false);
    vm(this).users.editor.groups(["admins"]);
    vm(this).users.editor.permissions(["STATUS"]);
    vm(this).users.confirmEditUser();

    assert.deepEqual(this.updatedUsers[0], {
        name: "bob",
        active: false,
        permissions: ["STATUS"],
        groups: ["admins"]
    });
});

QUnit.test("user writes require admin rights and fresh credentials", function (assert) {
    let rejected = false;

    this.isAdmin = false;
    vm(this)
        .users.addUser({name: "carol"})
        .fail(() => (rejected = true));
    assert.ok(rejected, "no admin permission");
    assert.strictEqual(this.addedUsers.length, 0);

    this.isAdmin = true;
    this.credentialsSeen = false;
    rejected = false;
    vm(this)
        .users.addUser({name: "carol"})
        .fail(() => (rejected = true));
    assert.ok(rejected, "credentials need to be seen");
    assert.strictEqual(this.addedUsers.length, 0);
});

QUnit.test("removing a user calls the delete endpoint", function (assert) {
    vm(this).users.removeUser({name: "bob"});

    assert.deepEqual(this.deletedUsers, ["bob"]);
    assert.strictEqual(vm(this).users.listHelper.allSize(), 2);
});

QUnit.test("group responses provide lookups and defaults", function (assert) {
    assert.deepEqual(vm(this).groups.defaults, ["users", "guests"]);
    assert.strictEqual(vm(this).groups.lookup.power.name, "Power");
    assert.strictEqual(vm(this).groups.groupsList().length, 4);

    vm(this).groups.currentGroup(vm(this).groups.lookup.users);
    assert.strictEqual(vm(this).groups.editor.header(), 'Edit group "Users"');
    assert.notOk(vm(this).groups.editor.new());
    assert.strictEqual(vm(this).groups.editor.default(), true);
});

QUnit.test("adding a group derives a sanitized key", function (assert) {
    const editor = vm(this).groups.editor;
    vm(this).groups.currentGroup(undefined);
    editor.name("My Group!");
    editor.description("custom");
    editor.permissions(["STATUS"]);
    editor.subgroups([]);
    editor.default(false);

    vm(this).groups.confirmAddGroup();

    assert.deepEqual(this.addedGroups[0], {
        key: "my_group",
        name: "My Group!",
        description: "custom",
        permissions: ["STATUS"],
        subgroups: [],
        default: false
    });
    assert.strictEqual(vm(this).groups.currentGroup(), undefined);
});

QUnit.test("subgroup rules reject fixed, own and circular groups", function (assert) {
    const editor = vm(this).groups.editor;
    vm(this).groups.lookup = {
        users: {key: "users", toggleable: true, dangerous: false, subgroups: []},
        guests: {key: "guests", toggleable: true, dangerous: true, subgroups: []},
        power: {key: "power", toggleable: true, dangerous: false, subgroups: ["users"]},
        admins: {
            key: "admins",
            toggleable: false,
            dangerous: false,
            subgroups: []
        }
    };

    assert.ok(
        editor.subgroupUnselectableReason({key: "admins", toggleable: false}),
        "fixed groups cannot be nested"
    );

    editor.key("users");
    assert.ok(
        editor.subgroupUnselectableReason({key: "users", toggleable: true}),
        "a group cannot contain itself"
    );

    editor.key("guests");
    assert.ok(
        editor.subgroupUnselectableReason({
            key: "dangerous",
            toggleable: true,
            dangerous: true
        }),
        "guests cannot contain dangerous groups"
    );

    editor.key("users");
    assert.ok(
        editor.subgroupUnselectableReason({key: "power", toggleable: true}),
        "a cycle is rejected"
    );

    editor.key("power");
    assert.ok(
        editor.subgroupSelectable({
            key: "admins",
            toggleable: true,
            dangerous: false
        }),
        "an unrelated group is selectable"
    );
});

QUnit.test("the guests group cannot get dangerous permissions", function (assert) {
    const editor = vm(this).groups.editor;

    editor.key("guests");
    assert.notOk(editor.permissionSelectable({key: "ADMIN", dangerous: true}));
    assert.ok(editor.permissionSelectable({key: "STATUS", dangerous: false}));

    editor.key("power");
    assert.ok(editor.permissionSelectable({key: "ADMIN", dangerous: true}));
});

QUnit.test(
    "group and permission lists resolve names and drop unknown keys",
    function (assert) {
        vm(this).groups.lookup = {
            users: {key: "users", name: "Users"},
            admins: {key: "admins", name: "Admins"}
        };
        vm(this).permissions.lookup = {
            STATUS: {key: "STATUS", name: "Status"},
            ADMIN: {key: "ADMIN", name: "Admin"}
        };

        assert.strictEqual(
            vm(this).groupList({groups: ["users", "admins", "missing"]}),
            "Admins, Users"
        );
        assert.strictEqual(vm(this).groupList({}), "");
        assert.strictEqual(vm(this).subgroupList({subgroups: ["admins"]}), "Admins");
        assert.strictEqual(
            vm(this).permissionList({permissions: ["STATUS", "ADMIN", "missing"]}),
            "Admin, Status"
        );
        assert.strictEqual(vm(this).permissionList(undefined), "");
    }
);

QUnit.test("permissions sort core entries before plugin entries", function (assert) {
    const sorted = [{name: "Alpha", plugin: "plug"}, {name: "Zeta"}, {name: "Beta"}].sort(
        vm(this).permissionComparator
    );

    assert.deepEqual(
        sorted.map((permission) => permission.name),
        ["Beta", "Zeta", "Alpha"]
    );
});

QUnit.test("user responses refresh the list and apikey visibility", function (assert) {
    vm(this).users.revealingApikeys(true);
    vm(this).users.fromResponse(this.usersResponse);

    assert.ok(vm(this).users.apikeysVisible());
    assert.strictEqual(vm(this).users.listHelper.allSize(), 2);

    vm(this).users.revealingApikeys(false);
    vm(this).users.fromResponse(this.usersResponse);
    assert.notOk(vm(this).users.apikeysVisible());
});
