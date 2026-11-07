import { useEffect, useMemo, useState } from 'react'

import { api } from './api/client'
import useRuntime from './api/useRuntime'
import Shell from './components/layout/Shell'
import ArcticHpPage from './features/arcticHp/ArcticHpPage'
import ClimateMasterPage from './features/climateMaster/ClimateMasterPage'
import GrundfosPage from './features/grundfos/GrundfosPage'
import DashboardPage from './features/dashboard/DashboardPage'
import LeakSensorPage from './features/leakSensor/LeakSensorPage'
import RtdPage from './features/rtd/RtdPage'
import SchedulingPage from './features/scheduling/SchedulingPage'
import ValvePage from './features/valves/ValvePage'

const TABS = [
  { id: 'dashboard', label: 'Live Overview' },
  { id: 'scheduling', label: 'Scheduling' },
  { id: 'rtd', label: 'RTD' },
  { id: 'valves', label: 'Valves' },
  { id: 'leak-sensors', label: 'Leak Sensor' },
  { id: 'arctic', label: 'Arctic HP' },
  { id: 'climate-master', label: 'ClimateMaster' },
  { id: 'grundfos', label: 'Grundfos Pumps' },
]

const DEFAULT_TAB = 'dashboard'

function resolveInitialTab() {
  if (typeof window === 'undefined') return DEFAULT_TAB
  const stored = window.localStorage.getItem('full-stack-emulator-active-tab')
  return TABS.some((tab) => tab.id === stored) ? stored : DEFAULT_TAB
}

function defaultRuntime() {
  return {
    rtd: {
      board_count: 0,
      invert_bits: false,
      reverse_byte_order: true,
      hardware_available: false,
      hardware_error: null,
      output_source: 'manual',
      board_bits: [],
      frame_bytes: [],
      sensors: [],
    },
    valves: { ball_valves: [], relay_detectors: [] },
    leak_sensors: { sensors: [] },
    arctic_hp: { server: { running: false, transport_available: false, port: '', message: '' }, devices: [] },
    grundfos: { transport_available: false, message: '', devices: [], groups: [], points: [], simulation_fields: [] },
    scheduling: { state: 'IDLE', row_count: 0, row: -1, step: null, recent: [], gate: {} },
  }
}

export default function App() {
  const [activeTab, setActiveTab] = useState(resolveInitialTab)
  const [config, setConfig] = useState(null)
  const { runtime, refresh: refreshRuntime, connection } = useRuntime(defaultRuntime)
  const [status, setStatus] = useState('Loading...')
  const [saving, setSaving] = useState(false)
  const [scheduleDraft, setScheduleDraft] = useState({})

  useEffect(() => {
    let cancelled = false
    let retry, controller
    const loadConfig = async () => {
      controller = new AbortController()
      const timeout = setTimeout(() => controller.abort(), 10000)
      try {
        const data = await api.getConfig(controller.signal)
        if (!cancelled) { setConfig(data); setStatus('Ready') }
      } catch (error) {
        if (!cancelled) {
          setStatus(`${error.name === 'AbortError' ? 'Configuration request timed out' : error.message || 'Configuration unavailable'} · retrying`)
          retry = setTimeout(loadConfig, 3000)
        }
      } finally { clearTimeout(timeout) }
    }
    loadConfig()
    return () => { cancelled = true; clearTimeout(retry); controller?.abort() }
  }, [])

  useEffect(() => {
    if (typeof window === 'undefined') return
    window.localStorage.setItem('full-stack-emulator-active-tab', activeTab)
  }, [activeTab])

  const handleConfigChange = async (nextConfig) => {
    setSaving(true)
    try {
      const saved = await api.putConfig(nextConfig)
      setConfig(saved)
      await refreshRuntime()
      setStatus('Config updated')
      return saved
    } catch (error) {
      setStatus(error.message || 'Config save failed')
      throw error
    } finally {
      setSaving(false)
    }
  }

  const page = useMemo(() => {
    if (!config) return null
    if (activeTab === 'dashboard') return <DashboardPage config={config} runtime={runtime} connection={connection} onNavigate={setActiveTab} />
    if (activeTab === 'grundfos') return <GrundfosPage config={config} runtime={runtime} onConfigChange={handleConfigChange} onStartGroup={async (id) => { await api.startGrundfosGroup(id); await refreshRuntime() }} onStopGroup={async (id) => { await api.stopGrundfosGroup(id); await refreshRuntime() }} onSetValue={async (id, field, value) => { await api.setGrundfosValue(id, field, value); await refreshRuntime() }} />
    if (activeTab === 'scheduling') return <SchedulingPage config={config} onConfigChange={handleConfigChange} runtime={runtime} scheduleDraft={scheduleDraft} onScheduleDraftChange={setScheduleDraft} onPreviewSchedule={api.previewSchedule} onPrepareSchedule={async (payload) => { await api.prepareSchedule(payload); await refreshRuntime() }} onStopSchedule={async () => { await api.stopSchedule(); await refreshRuntime() }} onClearSchedule={async () => { await api.clearSchedule(); await refreshRuntime() }} onDownloadScheduleLog={api.downloadScheduleLog} onOpenOverview={() => setActiveTab('dashboard')} />
    if (activeTab === 'rtd') return <RtdPage config={config} runtime={runtime} onConfigChange={handleConfigChange} onSetBoardBits={async (boardIndex, bits) => { await api.setBoardBits(boardIndex, bits); await refreshRuntime() }} />
    if (activeTab === 'valves') return <ValvePage config={config} runtime={runtime} onConfigChange={handleConfigChange} onValveOverride={async (valveId, voltage) => { await api.setValveOverride(valveId, voltage); await refreshRuntime() }} />
    if (activeTab === 'leak-sensors') return <LeakSensorPage config={config} runtime={runtime} onConfigChange={handleConfigChange} onSetVoltage={async (sensorId, voltage) => { await api.setLeakSensorVoltage(sensorId, voltage); await refreshRuntime() }} />
    if (activeTab === 'climate-master') return <ClimateMasterPage onLoadMocker={api.getClimateMasterMocker} />
    if (activeTab === 'arctic') return <ArcticHpPage config={config} runtime={runtime} onConfigChange={handleConfigChange} onStartServer={async () => { await api.startArcticServer(); await refreshRuntime() }} onStopServer={async () => { await api.stopArcticServer(); await refreshRuntime() }} onSetRegister={async (deviceId, address, value) => { await api.setArcticRegister(deviceId, address, value); await refreshRuntime() }} onResetDevice={async (deviceId) => { await api.resetArcticDevice(deviceId); await refreshRuntime() }} />
    return <DashboardPage config={config} runtime={runtime} connection={connection} onNavigate={setActiveTab} />
  }, [activeTab, config, runtime, scheduleDraft, connection, refreshRuntime])

  return (
    <Shell
      tabs={TABS}
      activeTab={activeTab}
      onTabChange={setActiveTab}
      status={connection.error ? `Backend unavailable · ${connection.error}` : saving ? 'Saving...' : status}
    >
      {connection.stale ? <div className="sync-alert is-warning overview-connection" role="status">{connection.lastUpdated ? `Device snapshot is stale. Last received ${new Date(connection.lastUpdated).toLocaleTimeString()}. ${connection.error || 'Waiting for the backend…'}` : `Connecting to backend… ${connection.error}`}</div> : null}
      {!config ? <p role="status">Loading device configuration…</p> : null}
      {runtime.scheduling?.row_count > 0 && runtime.scheduling.state !== 'IDLE' && ['rtd', 'valves'].includes(activeTab) ? <div className="page-grid">
        <p className="sync-alert is-warning">Synchronized replay owns the rig ({runtime.scheduling.state}). Stop Controller and clear the synchronized dataset on the Scheduling page to restore manual controls.</p>
        <fieldset disabled className="rig-owned-fieldset">{page}</fieldset>
      </div> : page}
    </Shell>
  )
}
