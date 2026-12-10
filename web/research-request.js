// Reuse a logical task only when the user resubmits the same unsuccessful request.
export function researchSender() {
  let pending;
  const signature = body => JSON.stringify({...body, chat:String(body.chat || '')});
  return async (body, post) => {
    const content = signature(body);
    if (pending?.content !== content) {
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      pending = {content, key:Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')};
    }
    const result = await post({...body, task_key:pending.key});
    if (result.cloud_failed) pending.content = signature({...body, chat:result.chat || body.chat});
    else pending = null;
    return result;
  };
}
