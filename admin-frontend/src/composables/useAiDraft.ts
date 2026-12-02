import { AI_TASK_ENTITY, type AiWriteTask } from '@/api/ai';
import { useAiAssist } from '@/composables/useAiAssist';

export type { AiFields } from '@/composables/useAiAssist';

/**
 * One AI draft at a time for one kind of entity (a brand sheet, or the hook
 * of a « Notre sélection » line): ask, follow the generation, review, accept
 * or reject. Kept for the pages of lot 2; the work is `useAiAssist`'s
 * (lot 6), on the content type of `task`.
 */
export function useAiDraft(task: AiWriteTask) {
  return useAiAssist(AI_TASK_ENTITY[task]);
}
