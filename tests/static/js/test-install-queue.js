QUnit.module("PluginInstallQueue");

function repoPlugin(id, archive) {
    return {
        id: id,
        title: id.toUpperCase(),
        archive: archive || "https://example.com/" + id + ".zip"
    };
}

QUnit.test("next returns pending entries in order", function (assert) {
    const a = repoPlugin("a");
    const b = repoPlugin("b");
    const queue = new PluginInstallQueue([a, b]);

    assert.equal(queue.size(), 2);
    assert.true(queue.hasPending());
    assert.false(queue.done());

    const first = queue.next();
    assert.equal(first.plugin, a);
    assert.equal(first.status, PluginInstallQueue.RUNNING);

    const second = queue.next();
    assert.equal(second.plugin, b);
    assert.equal(second.status, PluginInstallQueue.RUNNING);

    assert.null(queue.next());
    assert.false(queue.hasPending());
    assert.true(queue.hasRunning());
    assert.false(queue.done());
});

QUnit.test("finish records successes and failures", function (assert) {
    const queue = new PluginInstallQueue([repoPlugin("a"), repoPlugin("b")]);

    const first = queue.next();
    const finishedFirst = queue.finish(true, undefined, first.archive);
    assert.equal(finishedFirst.status, PluginInstallQueue.SUCCESS);
    assert.equal(finishedFirst.reason, undefined);

    const second = queue.next();
    const finishedSecond = queue.finish(false, "download timed out", second.archive);
    assert.equal(finishedSecond.status, PluginInstallQueue.FAILURE);
    assert.equal(finishedSecond.reason, "download timed out");

    assert.equal(queue.progress(), 2);
    assert.true(queue.done());
});

QUnit.test("finish falls back to the next entry without a source", function (assert) {
    const queue = new PluginInstallQueue([repoPlugin("a")]);

    queue.next();
    const entry = queue.finish(false);
    assert.equal(entry.status, PluginInstallQueue.FAILURE);
    assert.equal(entry.reason, "unknown error");
});

QUnit.test("queue continues after a failed install", function (assert) {
    const queue = new PluginInstallQueue([
        repoPlugin("a"),
        repoPlugin("b"),
        repoPlugin("c")
    ]);

    queue.next();
    queue.finish(false, "boom", repoPlugin("a").archive);

    assert.true(queue.hasPending());
    assert.false(queue.hasRunning());

    const next = queue.next();
    assert.equal(next.plugin.id, "b");

    queue.finish(true, undefined, repoPlugin("b").archive);

    const last = queue.next();
    assert.equal(last.plugin.id, "c");
});

QUnit.test("summary reports partial success", function (assert) {
    const queue = new PluginInstallQueue([
        repoPlugin("a"),
        repoPlugin("b"),
        repoPlugin("c")
    ]);

    queue.next();
    queue.finish(true, undefined, repoPlugin("a").archive);
    queue.next();
    queue.finish(false, "download timed out", repoPlugin("b").archive);
    queue.next();
    queue.finish(true, undefined, repoPlugin("c").archive);

    const summary = queue.summary();
    assert.equal(summary.total, 3);
    assert.equal(summary.success, 2);
    assert.equal(summary.failure, 1);
    assert.deepEqual(summary.succeeded, ["A", "C"]);
    assert.deepEqual(summary.failed, [
        {title: "B", id: "b", reason: "download timed out"}
    ]);
});

QUnit.test("finish matches queued server side installs by source", function (assert) {
    const a = repoPlugin("a");
    const b = repoPlugin("b");
    const queue = new PluginInstallQueue([a, b]);

    // both got queued, so both are marked running ...
    queue.next();
    queue.next();

    // ... but the server installs them in FIFO order anyway
    const first = queue.finish(true, undefined, a.archive);
    assert.equal(first.plugin, a);
    assert.true(queue.hasRunning());
    assert.false(queue.hasPending());

    const second = queue.finish(false, "boom", b.archive);
    assert.equal(second.plugin, b);
    assert.true(queue.done());
});

QUnit.test("empty queue is done immediately", function (assert) {
    const queue = new PluginInstallQueue([]);

    assert.equal(queue.size(), 0);
    assert.true(queue.done());
    assert.null(queue.next());
    assert.equal(queue.summary().total, 0);
});
