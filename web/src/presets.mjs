// The Python catalog uses tagged references. The web API accepts bare catalog names.
export function availablePresets(tool, examples) {
  const result = [];
  for (const [label, preset] of Object.entries(tool.presets ?? {})) {
    const inputs = {};
    let valid = true;
    for (const [name, raw] of Object.entries(preset)) {
      if (name === 'input_format' && raw === 'POSCAR') continue; // fixed by server
      const field = tool.fields.find(item => item.name === name);
      const value = typeof raw === 'string' ? raw.replace(/^example(?:_ml)?:/, '') : raw;
      if (!field || field.kind === 'folder' ||
          (field.kind === 'structure' && !examples.includes(value)) ||
          (field.options && !field.options.includes(value)) ||
          (field.min != null && value < field.min) ||
          (field.max != null && value > field.max)) {
        valid = false;
        break;
      }
      inputs[name] = value;
    }
    if (valid) result.push({ label, inputs });
  }
  return result;
}

export function initialValues(tool, examples, material = '') {
  const paired = tool.fields.filter(field => field.kind === 'structure').length > 1;
  const defaults = Object.fromEntries(tool.fields.map(field => [
    field.name, field.kind === 'structure' ? (paired ? '' : material || examples[0] || '') : field.default ?? '',
  ]));
  if (paired) {
    const preset = availablePresets(tool, examples)[0];
    if (preset) Object.assign(defaults, preset.inputs);
  }
  return defaults;
}
