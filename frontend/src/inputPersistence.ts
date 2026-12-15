import type { Source, TaskState, Settings, DisplaySettings } from './types'

export type SavedInput = Omit<Source, 'file' | 'url' | 'size' | 'speaker'> & {
  taskDraft: Settings
  algorithmDrafts: Record<string, Settings>
  display: DisplaySettings
}

// Persist configuration only: browser handles, frame images and runtime state
// must never be serialized into the server configuration file.
export function serializeInputs(inputs: Source[], tasks: Record<string, TaskState>): SavedInput[] {
  return inputs.filter(s => !!tasks[s.id]).map(s => ({
    id: s.id, name: s.name, kind: s.kind, location: s.location, online: s.online,
    contentId: s.contentId, streamUrl: s.streamUrl, deviceId: s.deviceId,
    recordingCode: s.recordingCode, recordViolations: s.recordViolations,
    collectTrainingData: s.collectTrainingData === true,
    roi: s.roi, ocrRoi: s.ocrRoi, loop: s.loop, incrementIds: s.incrementIds,
    uploadedVideo: s.uploadedVideo,
    taskDraft: tasks[s.id]!.draft,
    algorithmDrafts: tasks[s.id]!.algorithmDrafts || {},
    display: tasks[s.id]!.display!,
  }))
}
