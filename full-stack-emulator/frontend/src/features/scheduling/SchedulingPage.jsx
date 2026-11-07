import SynchronizedSchedulingPanel from './SynchronizedSchedulingPanel'

export default function SchedulingPage({ config, onConfigChange, runtime, scheduleDraft, onScheduleDraftChange, onPreviewSchedule, onPrepareSchedule, onStopSchedule, onClearSchedule, onDownloadScheduleLog, onOpenOverview }) {
  return <SynchronizedSchedulingPanel config={config} onConfigChange={onConfigChange} status={runtime.scheduling} draft={scheduleDraft} onDraftChange={onScheduleDraftChange}
    onPreview={onPreviewSchedule} onPrepare={onPrepareSchedule} onStop={onStopSchedule} onClear={onClearSchedule}
    onDownloadLog={onDownloadScheduleLog} onOpenOverview={onOpenOverview} />
}
