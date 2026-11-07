// Names are labels. IDs, controller targets and recorded columns keep their identity.
const TYPES = {
  rtd: ['rtd', 'sensors', null, 'sensor_name'],
  pump: ['grundfos', 'devices', 'pump', 'id'],
  valve: ['valves', 'ball_valves', null, 'id'],
  leak: ['leak_sensors', 'sensors', null, 'id'],
  arctic: ['arctic_hp', 'devices', null, 'device_id'],
  climate_master: ['climate_master', 'devices', 'heat_pump', 'id'],
}
const DEFAULTS = { pump: 'Grundfos Pump', valve: 'Valve', leak: 'Leak Sensor', arctic: 'Arctic',
  climate_master: 'ClimateMaster', cm_circulation: 'ClimateMaster circulation' }
const VIRTUAL = new Set(['arctic', 'climate_master', 'cm_circulation'])

function locate(config, family, id) {
  const spec = TYPES[family]
  if (!spec) return { index: -1 }
  const [section, collection, nested, idField] = spec
  const items = config[section]?.[collection] || []
  const index = items.findIndex((item) => String((nested ? item[nested] : item)[idField]) === String(id))
  return { section, collection, nested, items, index }
}

export function deviceName(config = {}, family, id) {
  const { items, index, nested } = locate(config, family, id)
  const item = items?.[index]
  const configured = (nested ? item?.[nested] : item)?.name?.trim()
  return configured || config.device_names?.[`${family}:${id}`]?.trim() ||
    (family === 'rtd' ? String(id) : `${DEFAULTS[family] || family} ${id}`)
}

export function bindingDeviceName(config, binding) {
  if (binding.family === 'mocker') {
    const [prefix, id] = String(binding.field).split('.')
    return deviceName(config, prefix === 'cm' ? 'climate_master' : prefix, id)
  }
  return deviceName(config, binding.family, binding.device)
}

export function renameDevice(config, family, id, value) {
  const name = String(value).trim()
  if (!name) throw new Error('Enter a card name.')
  const { section, collection, nested, items, index } = locate(config, family, id)
  if (index >= 0) {
    const updated = items.map((item, i) => i !== index ? item : nested ?
      { ...item, [nested]: { ...item[nested], name } } : { ...item, name })
    return { ...config, [section]: { ...config[section], [collection]: updated } }
  }
  if (!VIRTUAL.has(family)) throw new Error('This device is no longer configured. Refresh and try again.')
  return { ...config, device_names: { ...config.device_names, [`${family}:${id}`]: name } }
}
