import type { PersonReview, ReviewLabel, ViolationRecord } from './types'

export const reviewOptions = [
  { key: 'no_helmet', text: '未佩戴安全帽' },
  { key: 'no_vest', text: '未穿安全服' },
  { key: 'compliant', text: '合规' },
] as const

export function toggleReview(labels: ReviewLabel[], key: ReviewLabel): ReviewLabel[] {
  if (labels.includes(key)) return labels.filter(label => label !== key)
  if (key === 'compliant') return ['compliant']
  return reviewOptions.map(option => option.key)
    .filter(label => label !== 'compliant' && (label === key || labels.includes(label)))
}

export function reviewChanged(labels: ReviewLabel[], original?: PersonReview | null) {
  const saved = original?.labels ?? []
  return labels.length !== saved.length || labels.some(label => !saved.includes(label))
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
