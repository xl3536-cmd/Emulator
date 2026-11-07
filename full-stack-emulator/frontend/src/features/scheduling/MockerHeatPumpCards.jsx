import DeviceSummaryCard from '../dashboard/DeviceSummaryCard'
import { mockedHeatPumpDevices } from '../dashboard/deviceOverview'

export default function MockerHeatPumpCards({ schedule, families, config }) {
  const devices = mockedHeatPumpDevices(schedule, config).filter((device) => !families || families.includes(device.mockerFamily))
  return devices.length ? <div className="overview-device-grid">{devices.map((device) => <DeviceSummaryCard key={device.key} device={device} />)}</div> : null
}
