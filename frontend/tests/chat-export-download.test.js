import { mount } from '@vue/test-utils'
import { effectScope, nextTick, ref } from 'vue'
import { expect, it } from 'vitest'
import ChatExportDialog from '../components/chat/ChatExportDialog.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import { useChatExport } from '../composables/chat/useChatExport'

it('keeps the finished ZIP download in the authenticated window', async () => {
  const scope = effectScope()
  const privacyMode = ref(false)
  const selectedContact = ref(null)
  const state = scope.run(() => useChatExport({
    apiBase: '/api', contacts: ref([]), selectedAccount: ref('example'), selectedContact, privacyMode
  }))
  state.exportJob.value = { status: 'running', exportId: 'example-1', options: { outputMode: 'zip' } }
  const wrapper = mount(ChatExportDialog, {
    props: { state: { ...state, selectedContact, privacyMode } },
    global: { components: { ErrorNotice } }
  })
  try {
    const selector = 'a[href="/api/chat/exports/example-1/download"]'
    expect(wrapper.find(selector).exists()).toBe(false)
    state.exportJob.value.status = 'done'
    await nextTick()
    const link = wrapper.get(selector)
    expect(link.attributes('target')).toBeUndefined()
    expect(link.element.hasAttribute('download')).toBe(true)
  } finally {
    wrapper.unmount()
    scope.stop()
  }
})
