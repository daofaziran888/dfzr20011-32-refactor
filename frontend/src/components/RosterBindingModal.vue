<template>
  <div class="modal-backdrop" data-testid="binding-modal" @click.self="emit('close')">
    <div class="modal binding-modal" role="dialog" aria-modal="true" aria-label="岸线影像绑定">
      <header class="binding-head">
        <div>
          <h3>岸线影像绑定 · 观测挂图核认</h3>
          <p class="binding-point" data-testid="binding-point">
            {{ point['观测点位'] ?? point.id }}
            <span class="binding-code">{{ point['登记编号'] ?? '' }}</span>
            <span class="badge" :data-status="String(point.status)">名册出具状态：{{ point.status }}</span>
          </p>
          <p v-if="view?.scope_label" class="binding-scope">本名单范围：{{ view.scope_label }}<span v-if="view.in_roster">（该点属于本次名册）</span></p>
        </div>
        <button class="btn ghost" type="button" data-testid="binding-close" @click="emit('close')">关闭</button>
      </header>

      <p v-if="loading" class="binding-hint">正在读取既有影像绑定…</p>
      <p v-else-if="errorMessage" class="error-text" data-testid="binding-error">{{ errorMessage }}</p>
      <p v-else-if="message" class="binding-message" data-testid="binding-message">{{ message }}</p>

      <template v-if="view">
        <div class="operator-row">
          <label class="operator-field">
            <span>挂接登记人</span>
            <input v-model="registrar" data-testid="binding-operator" placeholder="登记人员姓名" />
          </label>
          <label class="operator-field">
            <span>核认复测员（须为另一名）</span>
            <input v-model="verifier" data-testid="verify-operator" placeholder="复测员姓名" />
          </label>
        </div>

        <section class="binding-section">
          <h4>已挂接的观测挂图（{{ view.bound_total }}，已核认 {{ view.verified_total }}）</h4>
          <ul v-if="view.bound.length" class="photo-list">
            <li v-for="item in view.bound" :key="item.photo.id" class="photo-item" :data-testid="`bound-photo-${item.photo.id}`">
              <div class="photo-meta">
                <strong data-testid="bound-photo-code">{{ item.photo['登记编号'] }}</strong>
                <span>{{ item.photo['图片描述'] }}</span>
                <span class="photo-location">{{ item.photo['拍摄位置'] }}</span>
                <span class="badge" :class="{ verified: item.verified }" :data-testid="`link-state-${item.photo.id}`">
                  {{ item.verified ? `已核认 · ${item.state.verified_by ?? ''}` : `未核认 · 挂接人 ${item.state.bound_by ?? '—'}` }}
                </span>
              </div>
              <button
                v-if="!item.verified"
                class="btn primary"
                type="button"
                :data-testid="`verify-photo-${item.photo.id}`"
                :disabled="busy"
                @click="verify(item.photo.id)"
              >
                核认照片
              </button>
            </li>
          </ul>
          <p v-else class="binding-hint">该观测点还没有挂接影像。</p>
          <button
            v-if="view.bound.length && view.all_verified"
            class="btn primary complete-btn"
            type="button"
            data-testid="complete-retest"
            :disabled="busy"
            @click="complete"
          >
            全部核认完成，办理复测收口
          </button>
        </section>

        <section class="binding-section">
          <h4>可挂接的观测挂图（当前可办 · 仅本名单范围，{{ view.candidates.length }}）</h4>
          <ul v-if="view.candidates.length" class="photo-list">
            <li v-for="photo in view.candidates" :key="photo.id" class="photo-item candidate" :data-testid="`candidate-photo-${photo.id}`">
              <div class="photo-meta">
                <strong>{{ photo['登记编号'] }}</strong>
                <span>{{ photo['图片描述'] }}</span>
                <span class="photo-location">{{ photo['拍摄位置'] }} · {{ photo['拍摄时间'] }}</span>
                <span class="badge" :data-status="String(photo.status)">{{ photo.status }}</span>
              </div>
              <button
                class="btn"
                type="button"
                :data-testid="`attach-photo-${photo.id}`"
                :disabled="busy"
                @click="attach(photo.id)"
              >
                挂上
              </button>
            </li>
          </ul>
          <p v-else class="binding-hint">没有符合“当前可办且属于这份名单”的候挂挂图。</p>
        </section>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  bindBanklinePhoto,
  completeBanklineRetest,
  getBanklineBindingView,
  verifyBanklinePhoto,
} from '@/api/backend-service'
import type { BindingView, EntryRow } from '@/data/types'
import { getOperatorName, setOperatorName } from '@/utils/roster-session'

const props = defineProps<{ point: EntryRow; rosterId?: string | null }>()
const emit = defineEmits<{
  (event: 'close'): void
  (event: 'changed'): void
  (event: 'completed'): void
}>()

const view = ref<BindingView | null>(null)
const loading = ref(true)
const busy = ref(false)
const message = ref('')
const errorMessage = ref('')
const registrar = ref(getOperatorName('registrar'))
const verifier = ref(getOperatorName('verifier'))

async function load() {
  loading.value = true
  errorMessage.value = ''
  try {
    view.value = await getBanklineBindingView(Number(props.point.id), props.rosterId ?? null)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '影像绑定读取失败'
  } finally {
    loading.value = false
  }
}

async function attach(photoId: number) {
  busy.value = true
  message.value = ''
  errorMessage.value = ''
  setOperatorName('registrar', registrar.value)
  try {
    const result = await bindBanklinePhoto(
      Number(props.point.id),
      photoId,
      registrar.value,
      props.rosterId ?? null,
    )
    if (!result.ok) {
      errorMessage.value = result.message
      return
    }
    message.value = result.message
    emit('changed')
    await load()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '挂接失败'
  } finally {
    busy.value = false
  }
}

async function verify(photoId: number) {
  busy.value = true
  message.value = ''
  errorMessage.value = ''
  setOperatorName('verifier', verifier.value)
  try {
    const result = await verifyBanklinePhoto(photoId, Number(props.point.id), verifier.value)
    if (!result.ok) {
      errorMessage.value = result.message
      return
    }
    message.value = result.message
    emit('changed')
    await load()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核认失败'
  } finally {
    busy.value = false
  }
}

async function complete() {
  busy.value = true
  message.value = ''
  errorMessage.value = ''
  setOperatorName('verifier', verifier.value)
  try {
    const result = await completeBanklineRetest(Number(props.point.id), verifier.value)
    if (!result.ok) {
      errorMessage.value = result.message
      return
    }
    message.value = result.message
    emit('completed')
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '复测收口失败'
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>
