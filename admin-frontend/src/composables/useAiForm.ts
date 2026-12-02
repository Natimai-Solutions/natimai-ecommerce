import { inject, provide, type InjectionKey } from 'vue';

/**
 * The form an AI help writes into (lot 6). A draft is written from the
 * stored row and saved by the server: accepting it while the form holds
 * unsaved edits would replace them in the form without a word, and the
 * server's conflict check cannot see them. So while `isDirty()`, the AI
 * help asks to save first (an advice, which reads the form, stays open);
 * once a draft is accepted, `take()` records the form as saved again.
 */
export interface AiFormGuard {
  isDirty: () => boolean;
  take: () => void;
}

const AI_FORM_KEY: InjectionKey<AiFormGuard | null> = Symbol('aiForm');

/** The page's (or the card's) form, for every AI help inside it; `null`
 * for a part that writes elsewhere (the media library's own alt). */
export function provideAiForm(guard: AiFormGuard | null): void {
  provide(AI_FORM_KEY, guard);
}

/** The form around this AI help, if any (none: no unsaved-edit check, as
 * on the forms of lots 1 to 5). */
export function useAiForm(): AiFormGuard | null {
  return inject(AI_FORM_KEY, null);
}
