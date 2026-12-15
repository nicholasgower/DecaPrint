// CI splits one browser's suite between jobs with PLAYWRIGHT_SHARD=<current>/<total>,
// and hands the split to Playwright, which shards whole test files: a spec file
// never runs in two shards at once. An unset value runs the whole suite, as for
// local runs.
function parseShard(value) {
    const match = /^([1-9]\d*)\/([1-9]\d*)$/.exec(value);
    const current = match ? Number(match[1]) : NaN;
    const total = match ? Number(match[2]) : NaN;
    if (!match || current > total) {
        throw new Error(
            `PLAYWRIGHT_SHARD="${value}" is not a shard of the form <current>/<total>, ` +
                `such as 1/2`
        );
    }
    return {current, total};
}

module.exports = {parseShard};
