export const CHAT_STORAGE_KEY_PREFIX = "iqbal_ai_active_conv_";

export function readStoredConversationId(userId: string | undefined): string | null {
  if (!userId) return null;
  try {
    return window.sessionStorage.getItem(`${CHAT_STORAGE_KEY_PREFIX}${userId}`);
  } catch {
    return null;
  }
}

export function writeStoredConversationId(
  userId: string | undefined,
  conversationId: string | null
): void {
  if (!userId) return;
  try {
    const key = `${CHAT_STORAGE_KEY_PREFIX}${userId}`;
    if (conversationId) {
      window.sessionStorage.setItem(key, conversationId);
    } else {
      window.sessionStorage.removeItem(key);
    }
  } catch {
    // Ignore storage unavailability in restricted browser contexts.
  }
}

export function clearAllChatSessionStorage(): void {
  try {
    const storage = window.sessionStorage;
    const keysToRemove: string[] = [];
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (key && key.startsWith(CHAT_STORAGE_KEY_PREFIX)) {
        keysToRemove.push(key);
      }
    }
    for (const key of keysToRemove) {
      storage.removeItem(key);
    }
  } catch {
    // Ignore storage unavailability in restricted browser contexts.
  }
}
