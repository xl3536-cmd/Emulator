const API_BASE = import.meta.env.VITE_API_BASE || ''

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  if (!response.ok) {
    const text = await response.text()
    let message = text || `HTTP ${response.status}`
    try {
      const payload = JSON.parse(text)
      if (typeof payload.detail === 'string') message = payload.detail
      else if (Array.isArray(payload.detail)) {
        message = payload.detail.map((item) => `${(item.loc ?? []).filter((part) => part !== 'body').join('.')}: ${item.msg}`).join('; ')
      }
    } catch {
      // Proxies can return plain-text errors instead of FastAPI JSON.
    }
    throw new Error(message)
  }
  if (response.status === 204) {
    return null
  }
  return response.json()
}

export const api = {
  getConfig: (signal) => request('/api/config', { signal }),
  putConfig: (config) => request('/api/config', { method: 'PUT', body: JSON.stringify(config) }),
  getRuntime: (signal) => request('/api/runtime', { signal }),
  previewSchedule: (payload) => request('/api/runtime/scheduling/preview', { method: 'POST', body: JSON.stringify(payload) }),
  prepareSchedule: (payload) => request('/api/runtime/scheduling/prepare', { method: 'POST', body: JSON.stringify(payload) }),
  stopSchedule: () => request('/api/runtime/scheduling/stop', { method: 'POST' }),
  clearSchedule: () => request('/api/runtime/scheduling/clear', { method: 'POST' }),
  downloadScheduleLog: async () => {
    const response = await fetch(`${API_BASE}/api/runtime/scheduling/log`)
    if (!response.ok) throw new Error('Sync log is unavailable')
    const url = URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = url; link.download = 'emulator-sync.jsonl'
    document.body.appendChild(link); link.click(); link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  },
  startGrundfosGroup: (deviceId) => request(`/api/runtime/grundfos/${deviceId}/start`, { method: 'POST' }),
  stopGrundfosGroup: (deviceId) => request(`/api/runtime/grundfos/${deviceId}/stop`, { method: 'POST' }),
  setGrundfosValue: (deviceId, field, value) => request(`/api/runtime/grundfos/${deviceId}/values/${field}`, { method: 'POST', body: JSON.stringify({ value }) }),
  setBoardBits: (boardIndex, bits) => request(`/api/runtime/rtd/boards/${boardIndex}`, { method: 'POST', body: JSON.stringify({ bits }) }),
  setValveOverride: (valveId, voltage) => request(`/api/runtime/valves/${valveId}/input-override`, { method: 'POST', body: JSON.stringify({ voltage }) }),
  setLeakSensorVoltage: (sensorId, voltage) => request(`/api/runtime/leak-sensors/${sensorId}/voltage`, { method: 'POST', body: JSON.stringify({ voltage }) }),
  getClimateMasterMocker: (signal) => request('/api/runtime/climate-master/mocker', { signal }),
  startArcticServer: () => request('/api/runtime/arctic-hp/server/start', { method: 'POST' }),
  stopArcticServer: () => request('/api/runtime/arctic-hp/server/stop', { method: 'POST' }),
  setArcticRegister: (deviceId, address, value) => request(`/api/runtime/arctic-hp/${deviceId}/registers/${address}`, { method: 'POST', body: JSON.stringify({ value }) }),
  resetArcticDevice: (deviceId) => request(`/api/runtime/arctic-hp/${deviceId}/reset`, { method: 'POST' }),
}
