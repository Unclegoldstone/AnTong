import type { PersonReview, ReviewLabel, ViolationRecord } from './types'

export type ReviewMove = 'next_pending' | 'previous_reviewed'
export type HistoryFilters = { source: string; date: string; task_id: string }

export function reviewShortcut(event: KeyboardEvent): ReviewMove | undefined {
  if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
  const target = event.target as HTMLElement | null
  if (target?.isContentEditable || target?.closest?.('select, textarea, input:not([type=checkbox]), [role=combobox]')) return
  if (event.key === 'ArrowDown') return 'next_pending'
  if (event.key === 'ArrowUp') return 'previous_reviewed'
}

export const reviewOptions = [
  { key: 'no_helmet', text: '未佩戴安全帽' },
  { key: 'no_vest', text: '未穿安全服' },
  { key: 'compliant', text: '合规' },
] as const

export function toggleReview(labels: ReviewLabel[], key: ReviewLabel): ReviewLabel[] {
  // 复核必须有结论。只剩一项时可直接改选，不能清空或隐式改判为合规。
  if (labels.includes(key)) return labels.length === 1 ? labels : labels.filter(label => label !== key)
  if (key === 'compliant') return ['compliant']
  return reviewOptions.map(option => option.key)
    .filter(label => label !== 'compliant' && (label === key || labels.includes(label)))
}

export function reviewChanged(labels: ReviewLabel[], original?: PersonReview | null) {
  const saved = original?.labels ?? []
  return labels.length !== saved.length || labels.some(label => !saved.includes(label))
}

export interface ReviewEdit {
  labels: ReviewLabel[]
  revision: number
}

// 每次发出完整选择。请求期间的连点只保留该人的最新意图，下一次提交使用服务端返回的版本。
export async function flushReviewEdits(
  edits: Map<number, ReviewEdit>,
  submit: (index: number, edit: ReviewEdit) => Promise<PersonReview>,
  failed: (index: number, reason: unknown) => void,
) {
  while (edits.size) {
    const [index, edit] = edits.entries().next().value!
    try {
      const saved = await submit(index, edit)
      const latest = edits.get(index)
      if (latest && reviewChanged(latest.labels, saved)) {
        edits.set(index, { labels: latest.labels, revision: saved.revision })
        continue
      }
    } catch (reason) {
      // 版本冲突或网络失败时不自动覆盖他人的结论。
      failed(index, reason)
    }
    edits.delete(index)
  }
}

export function reviewState(review?: PersonReview | null) {
  if (!review) return 'pending'
  return review.labels.includes('compliant') ? 'compliant' : 'violation'
}

export function reviewSummary(record: ViolationRecord) {
  const count = record.output.annotations.length
  if (!count) return '无可复核对象'
  const pending = record.pending_people ?? count
  if (pending) return `待复核 ${pending} / ${count} 人`
  const violations = record.person_reviews?.filter(review => reviewState(review) === 'violation').length ?? 0
  return violations ? `已复核 · 违规 ${violations} 人` : '已复核 · 全部合规'
}
