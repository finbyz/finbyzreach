const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const TEXT = {choose: 'Choose one', pending: 'Check your inbox', subscribed: 'You are subscribed', error: 'Not saved'};

// The script of /subscribe, with the Jinja values the server fills in.
function pageScript() {
    const html = fs.readFileSync(path.join(__dirname, '../finbyzreach/www/subscribe.html'), 'utf8');
    const script = html.split('<script>').map(part => part.split('</script>')[0])
        .find(part => part.includes("getElementById('subscription-registration')"));
    assert.ok(script, 'the sign-up script is on the page');
    const filled = script
        .replace(/\{\{ text\.(\w+) \| tojson \}\}/g, (_match, key) => JSON.stringify(TEXT[key]))
        .replace('{{ language | tojson }}', '"de"');
    assert.doesNotMatch(filled, /\{\{|\{%/, 'every Jinja value is filled');
    return filled;
}

function signUp({topics = ['Press'], email = 'ann@example.com', valid = true, answer, fails = false} = {}) {
    const calls = [];
    let submit, reported = 0, prevented = 0;
    const form = {
        addEventListener(name, handler) { if (name === 'submit') submit = handler; },
        querySelectorAll: () => topics.map(value => ({value})),
    };
    const elements = {
        'subscription-registration': form,
        'registration-result': {textContent: ''},
        'subscription-email': {value: email, checkValidity: () => valid, reportValidity() { reported += 1; }},
        'subscription-first-name': {value: 'Ann'},
        'subscription-last-name': {value: 'Test'},
    };
    const frappe = {call(options) {
        calls.push(options);
        if (fails) options.error(); else options.callback({message: answer});
    }};
    vm.runInNewContext(pageScript(), {frappe, document: {getElementById: id => elements[id] || null}});
    submit.call(form, {preventDefault() { prevented += 1; }});
    return {calls, reported, prevented, result: elements['registration-result'].textContent};
}

test('subscribe page: double opt-in off says the subscription is active', () => {
    assert.equal(signUp({answer: 'Subscribed'}).result, TEXT.subscribed);
});

test('subscribe page: double opt-in on asks to confirm by email', () => {
    assert.equal(signUp({answer: 'Pending'}).result, TEXT.pending);
});

test('subscribe page: sends the chosen types, the names and the page language', () => {
    const {calls, prevented} = signUp({topics: ['Press', 'Marketing'], answer: 'Pending'});
    assert.equal(prevented, 1);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].method, 'finbyzreach.subscription_preferences.request_public_subscriptions');
    assert.deepEqual(JSON.parse(JSON.stringify(calls[0].args)), {
        email: 'ann@example.com', selected_topics: ['Press', 'Marketing'], language: 'de', first_name: 'Ann', last_name: 'Test',
    });
});

test('subscribe page: nothing chosen or a wrong address sends nothing', () => {
    const none = signUp({topics: []});
    assert.equal(none.calls.length, 0);
    assert.equal(none.result, TEXT.choose);
    const wrong = signUp({email: 'ann@', valid: false});
    assert.equal(wrong.calls.length, 0);
    assert.equal(wrong.reported, 1);
});

test('subscribe page: a failed request says it was not saved', () => {
    assert.equal(signUp({fails: true}).result, TEXT.error);
});
