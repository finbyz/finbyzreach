const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Runs form_list.js with a small Frappe stand-in and returns the dialog it opens.
function open({ doctypeList, folders = [] }) {
    const calls = [], messages = [], routes = [];
    let resolveList, rejectList;
    const listPromise = new Promise((resolve, reject) => { resolveList = resolve; rejectList = reject; });
    const dialogs = [];
    class Dialog {
        constructor(config) {
            this.config = config;
            this.values = Object.fromEntries(config.fields.map(field => [field.fieldname, field.default ?? '']));
            this.targetOptions = null;
            this.hidden = false;
            dialogs.push(this);
        }
        show() {}
        hide() { this.hidden = true; }
        get_value(name) { return this.values[name]; }
        set_value(name, value) { this.values[name] = value; }
        get_field() { return { set_data: data => { this.targetOptions = data; } }; }
    }
    const frappe = {
        listview_settings: {},
        provide(name) { name.split('.').slice(1).reduce((object, key) => (object[key] = object[key] || {}), frappe); },
        db: { get_list: async () => folders },
        ui: { Dialog },
        msgprint: text => messages.push(text),
        set_route: (...parts) => routes.push(parts),
        call: options => {
            calls.push(options);
            if (options.method === 'forms_pro.api.form.get_doctype_list') return listPromise.then(message => ({ message }));
            return Promise.resolve({ message: { form_document: 'FORM-1' } });
        },
    };
    const context = { frappe, __: (text, args) => (args ? text.replace('{0}', args[0]) : text), window: {}, document: { addEventListener() {} }, setTimeout };
    vm.runInNewContext(
        fs.readFileSync(path.join(__dirname, '../finbyzreach/public/js/doctype_list_js/form_list.js'), 'utf8'),
        context,
    );
    const started = frappe.megasol_marketing.new_form('Marketing');
    return { started, dialogs, calls, messages, routes, resolveList: list => resolveList(list), rejectList: () => rejectList(new Error('no')), listPromise };
}

const settle = () => new Promise(resolve => setImmediate(resolve));

test('the dialog opens with Lead as the target and single page', async () => {
    const env = open({});
    await env.started;
    const dialog = env.dialogs[0];
    assert.equal(dialog.get_value('target'), 'Lead');
    assert.equal(dialog.get_value('pages'), 'Single page');
});

test('Create before the DocType list has arrived asks to try again and creates nothing', async () => {
    const env = open({});
    await env.started;
    env.dialogs[0].set_value('form_name', 'Contact form');
    await env.dialogs[0].config.primary_action(env.dialogs[0].values);
    assert.match(env.messages[0], /still loading/);
    assert.equal(env.calls.filter(call => call.method.includes('create_form')).length, 0);
});

test('a DocType that is not in the list is refused once the list is there', async () => {
    const env = open({});
    await env.started;
    env.resolveList(['Lead', 'Contact']);
    await settle();
    const dialog = env.dialogs[0];
    dialog.set_value('form_name', 'Contact form');
    dialog.set_value('target', 'Nope');
    await dialog.config.primary_action(dialog.values);
    assert.match(env.messages[0], /Pick a DocType/);
    assert.equal(env.calls.filter(call => call.method.includes('create_form')).length, 0);
});

test('Lead and multi-page create a form with that DocType, and the designer opens', async () => {
    const env = open({});
    await env.started;
    env.resolveList(['Lead', 'Contact']);
    await settle();
    const dialog = env.dialogs[0];
    dialog.set_value('form_name', 'Contact form');
    dialog.set_value('pages', 'Multi-page');
    await dialog.config.primary_action(dialog.values);
    const create = env.calls.find(call => call.method.includes('create_form'));
    assert.equal(create.method, 'forms_pro.utils.form_generator.create_form_with_doctype');
    assert.deepEqual({ ...create.args }, { form_name: 'Contact form', folder: '', pages: 'multi', doctype: 'Lead' });
    assert.deepEqual(env.routes[0], ['forms-pro-designer', 'FORM-1', 'Marketing']);
    assert.equal(dialog.hidden, true);
});

test('clearing the target creates a form with a list of its own', async () => {
    const env = open({});
    await env.started;
    env.resolveList(['Lead']);
    await settle();
    const dialog = env.dialogs[0];
    dialog.set_value('form_name', 'Own list');
    dialog.set_value('target', '');
    await dialog.config.primary_action(dialog.values);
    const create = env.calls.find(call => call.method.includes('create_form'));
    assert.equal(create.method, 'forms_pro.utils.form_generator.create_form');
    assert.equal('doctype' in create.args, false);
    assert.equal(create.args.pages, 'single');
});

test('a user who may not create Lead records falls back to Contact, else to nothing', async () => {
    const withContact = open({});
    await withContact.started;
    withContact.resolveList(['Contact']);
    await settle();
    assert.equal(withContact.dialogs[0].get_value('target'), 'Contact');

    const neither = open({});
    await neither.started;
    neither.resolveList(['Customer']);
    await settle();
    assert.equal(neither.dialogs[0].get_value('target'), '');
});

test('if the DocType list fails to load, the default Lead is cleared and Create is not blocked forever', async () => {
    const env = open({});
    await env.started;
    env.listPromise.catch(() => {});
    env.rejectList();
    await settle();
    const dialog = env.dialogs[0];
    assert.equal(dialog.get_value('target'), '');
    dialog.set_value('form_name', 'Own list');
    await dialog.config.primary_action(dialog.values);
    assert.equal(env.messages.length, 0);
    assert.ok(env.calls.some(call => call.method === 'forms_pro.utils.form_generator.create_form'));
});
