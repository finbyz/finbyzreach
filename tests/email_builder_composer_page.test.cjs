const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SOURCE = fs.readFileSync(path.join(__dirname, '../finbyzreach/public/js/email_builder_composer.js'), 'utf8');
const SIGNATURE = '<br><p>My signature</p>';
const QUOTE = '<div>---</div><blockquote>Earlier mail</blockquote>';
const page = text => `<!doctype html><html><body>${text}</body></html>`;

/* CORE_COMPOSER=<path to frappe's communication.js> runs the same tests on the real methods. */
function real_methods(names) {
    const core = fs.readFileSync(process.env.CORE_COMPOSER, 'utf8');
    return names.map(name => {
        const start = core.search(new RegExp(`\\n\\t(async )?${name}\\(.*\\) \\{\\n`));
        assert.ok(start > 0, name);
        return core.slice(start, core.indexOf('\n\t}\n', start) + 4);
    }).join('\n');
}

const STAND_IN = `
    async set_content() {
        if (this.content_set) return;
        let message = this.message || (await localforage.getItem(this.frm.doctype + this.frm.docname)) || '';
        if (!this.message) {
            await this.dialog.set_value('use_html', (await localforage.getItem(this.frm.doctype + this.frm.docname + '_use_html')) || 0);
        }
        if (message) this.content_set = true;
        message += await this.get_signature('');
        if (this.is_a_reply) message = message.split(separator_regex)[0] + this.get_earlier_reply();
        await this.set_email_content(message);
    }
    async get_signature() { return '<br>' + frappe.boot.user.email_signature; }
    get_content_field() { return this.dialog.fields_dict[this.dialog.get_value('use_html') ? 'html_content' : 'content']; }
    get_email_content() { return this.get_content_field().get_value() || ''; }
    set_email_content(value) { return this.get_content_field().set_value(value); }
    save_as_draft() {
        const key = this.frm.doctype + this.frm.docname;
        this.save_item_in_local_forage(key, this.get_email_content().split(separator_regex)[0]);
        this.save_item_in_local_forage(key + '_use_html', this.dialog.get_value('use_html'));
    }
    get_last_edited_communication(clear) {
        const all = frappe.last_edited_communication;
        if (clear || !all[this.key]) all[this.key] = {};
        return all[this.key];
    }
    setup_last_edited_communication() {
        this.key = this.frm.docname;
        this.dialog.on_hide = () => $.extend(this.get_last_edited_communication(true), this.dialog.get_values());
    }
    async set_values_from_last_edited_communication() {
        if (this.message) return;
        const last_edited = this.get_last_edited_communication();
        if (!last_edited.content && !last_edited.html_content) return;
        if (this.is_a_reply) {
            last_edited.html_content = last_edited.html_content.split(separator_regex)[0] + this.get_earlier_reply();
        }
        await this.dialog.set_values(last_edited);
        this.content_set = true;
    }`;

function setup() {
    const store = {};
    const element = () => {
        const node = {on: () => node, trigger: () => node};
        for (const name of ['css', 'attr', 'insertAfter', 'parent', 'hide']) node[name] = () => node;
        const frame = {contentDocument: {addEventListener: (_event, handler) => { frame.input = handler; }}};
        node.get = () => frame;
        return node;
    };
    const $ = Object.assign(element, {extend: Object.assign});
    const context = vm.createContext({
        $, console, document: {}, window: {setTimeout() {}}, __: text => text,
        separator_regex: /<(?:div|p)(?:\s[^>]*)?>---<\/(?:div|p)>/i,
        strip_html: text => text.replace(/<[^>]*>/g, ''),
        frappe: {
            last_edited_communication: {},
            boot: {user: {email_signature: '<p>My signature</p>'}},
            utils: {is_html: () => true, debounce: action => action},
            views: {},
        },
    });
    const names = ['set_content', 'get_signature', 'get_content_field', 'get_email_content', 'set_email_content', 'save_as_draft',
        'get_last_edited_communication', 'setup_last_edited_communication', 'set_values_from_last_edited_communication'];
    const methods = process.env.CORE_COMPOSER ? real_methods(names) : STAND_IN;
    context.frappe.views.CommunicationComposer = vm.runInContext(`(localforage => class {${methods}
        hide_use_html_field() {} on_use_html_toggle() {}
    })`, context)({getItem: async key => store[key]}); // Only core can reach localforage, as on the real page.
    vm.runInContext(SOURCE, context);

    async function open(options = {}) {
        const field = () => ({value: '', $wrapper: element(), get_value() { return this.value; }, async set_value(value) { this.value = value; }});
        const fields_dict = {html_content: field(), content: field(), use_html: field()};
        const composer = Object.assign(new context.frappe.views.CommunicationComposer(), {
            frm: {doctype: 'Lead', docname: 'LEAD-1'},
            get_earlier_reply() { this.reply_set = true; return QUOTE; },
            save_item_in_local_forage(key, value) { store[key] = value; },
            dialog: {
                display: true, fields_dict,
                get_value: name => fields_dict[name].value,
                set_value: (name, value) => fields_dict[name].set_value(value),
                get_values: () => Object.fromEntries(Object.entries(fields_dict).map(([name, {value}]) => [name, value])),
                async set_values(values) { for (const name in values) if (fields_dict[name]) await fields_dict[name].set_value(values[name]); },
            },
        }, options);
        composer.setup_last_edited_communication();
        await composer.set_values_from_last_edited_communication();
        await composer.set_content();
        return composer;
    }

    /* What core does when a template is chosen. */
    async function choose(composer, html) {
        const existing = composer.get_email_content();
        await composer.dialog.set_value('use_html', 1);
        await composer.set_email_content(html + existing);
    }

    function type(composer, before, after) {
        const frame = composer.$builder_page.get(0);
        const show = html => {
            frame.contentDocument.body = {};
            frame.contentDocument.documentElement = {outerHTML: html.replace('<!doctype html>', '')};
        };
        show(composer.get_email_content());
        frame.onload();
        show(composer.get_email_content().replace(before, after));
        frame.input();
    }

    function forget_session() { context.frappe.last_edited_communication = {}; }
    return {open, choose, type, store, forget_session};
}

test('text typed in the page is back when the dialog is closed and opened again', async () => {
    const {open, choose, type} = setup();
    const first = await open();
    await first.dialog.set_value('content', '');
    await choose(first, page('Hello'));
    type(first, 'Hello', 'Hello Anna');
    first.dialog.on_hide();

    const second = await open();
    assert.equal(second.get_email_content(), page('Hello Anna'));
    assert.ok(second.$builder_page, 'the page is shown, not its code');
});

test('text typed in the page is stored as the draft, without a second signature', async () => {
    const {open, choose, type, store, forget_session} = setup();
    const first = await open();
    await first.dialog.set_value('content', '');
    await choose(first, page('Hello'));
    type(first, 'Hello', 'Hello Anna');
    assert.equal(store['LeadLEAD-1'], page('Hello Anna'));

    forget_session();
    assert.equal((await open()).get_email_content(), page('Hello Anna'));
});

test('typing that is reported after the dialog closed does not store a draft again', async () => {
    const {open, choose, type, store} = setup();
    const composer = await open();
    await choose(composer, page('Hello'));
    composer.dialog.display = false;
    type(composer, 'Hello', 'Hello Anna');
    assert.equal(store['LeadLEAD-1'], undefined);
});

test('another template replaces the page and keeps the quoted reply once', async () => {
    const {open, choose} = setup();
    const composer = await open({is_a_reply: true});
    await composer.dialog.set_value('content', QUOTE);
    await choose(composer, page('One'));
    assert.equal(composer.get_email_content(), page(`One${QUOTE}`));
    await choose(composer, page('Two'));
    assert.equal(composer.get_email_content(), page(`Two${QUOTE}`));
    await choose(composer, '<p>Plain</p>');
    assert.equal(composer.get_email_content(), `<p>Plain</p>${QUOTE}`);
});

test('a reopened reply is a complete page with one quoted reply', async () => {
    const {open, choose, forget_session} = setup();
    const first = await open({is_a_reply: true});
    await first.dialog.set_value('content', QUOTE);
    await choose(first, page('One'));
    first.save_as_draft();
    first.dialog.on_hide();
    assert.equal((await open({is_a_reply: true})).get_email_content(), page(`One${QUOTE}`));
    forget_session();
    assert.equal((await open({is_a_reply: true})).get_email_content(), page(`One${QUOTE}`));
});

test('an email that is not a page keeps its signature', async () => {
    const {open} = setup();
    assert.equal((await open()).get_email_content(), SIGNATURE);
});

test('a page opened with the dialog has no second signature', async () => {
    const {open} = setup();
    assert.equal((await open({message: page('Hello')})).get_email_content(), page('Hello'));
});

test('a stored draft that is not a page is back with its signature', async () => {
    const {open, store} = setup();
    store['LeadLEAD-1'] = '<p>Draft</p>';
    assert.equal((await open()).get_email_content(), `<p>Draft</p>${SIGNATURE}`);
});
