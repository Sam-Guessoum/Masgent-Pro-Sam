import test from 'node:test';
import assert from 'node:assert/strict';
import { initialValues, availablePresets } from '../src/presets.mjs';

test('paired inputs keep distinct endpoints, even after a global import', () => {
  const tool = {
    fields: ['initial', 'final'].map(name => ({ name, kind: 'structure' })),
    presets: { hop: { initial: 'example:start', final: 'example:end' } },
  };
  assert.deepEqual(initialValues(tool, ['start', 'end'], 'mp:mp-1'), { initial: 'start', final: 'end' });
  assert.deepEqual(initialValues(tool, ['start']), { initial: '', final: '' });
});

test('hide unavailable engines and strip tagged dataset references', () => {
  const tool = {
    fields: [{ name: 'engine', options: ['CHGNet'] }, { name: 'data', kind: 'csv', options: ['inputs'] }],
    presets: { unavailable: { engine: 'SevenNet' }, dataset: { data: 'example_ml:inputs' } },
  };
  assert.deepEqual(availablePresets(tool, []), [{ label: 'dataset', inputs: { data: 'inputs' } }]);
});

test('a single structure accepts an import and resets to the bundled default', () => {
  const tool = { fields: [{ name: 'host', kind: 'structure' }] };
  assert.equal(initialValues(tool, ['Al'], 'mp:mp-1').host, 'mp:mp-1');
  assert.equal(initialValues(tool, ['Al']).host, 'Al');
});
