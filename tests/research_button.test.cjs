const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function click(doctype, message, dirty = false) {
    const alerts = [], prompts = [];
    let handlers, reloads = 0, call;
    const frm = {
        doctype, doc: {name: 'REC-1'}, fields_dict: {}, has_perm: () => true, is_dirty: () => dirty,
        reload_doc() { reloads += 1; },
        add_custom_button(_label, action) { this.research = action; },
    };
    const frappe = {
        ui: {form: {on: (_doctype, value) => { handlers = value; }}},
        realtime: {on() {}, off() {}}, utils: {escape_html: text => text},
        call(options) { call = options; options.callback({message}); },
        show_alert: ({message: text}) => alerts.push(text),
        msgprint: text => prompts.push(text),
    };
    const file = path.join(__dirname, `../finbyzreach/public/js/${doctype.toLowerCase()}.js`);
    const __ = (text, values = []) => text.replace(/\{(\d)\}/g, (_match, index) => values[index]);
    vm.runInNewContext(fs.readFileSync(file, 'utf8'), {frappe, cur_frm: frm, window: {}, __});
    handlers.refresh(frm);
    frm.research();
    return {alerts, prompts, reloads, call};
}

for (const doctype of ['Lead', 'Customer']) {
    test(`${doctype}: research done at once by a site override reloads the form`, () => {
        const result = click(doctype, {company_overview: 'Makes roofs.'});
        assert.deepEqual(result.alerts, ['Research completed for REC-1']);
        assert.equal(result.reloads, 1);
        assert.equal(result.call.freeze, true);
    });

    test(`${doctype}: unsaved changes are not reloaded away`, () => {
        const result = click(doctype, {company_overview: 'Makes roofs.'}, true);
        assert.equal(result.reloads, 0);
        assert.match(result.prompts[0], /unsaved changes/);
    });

    test(`${doctype}: queued research says so and waits for the job`, () => {
        assert.match(click(doctype, {queued: true}).alerts[0], /Research started/);
        const running = click(doctype, {queued: false});
        assert.match(running.alerts[0], /already running/);
        assert.equal(running.reloads, 0);
    });
}
