import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  watch,
  type Ref,
} from "vue";
import { useDocumentVisibility } from "@vueuse/core";

const POLL_LIMIT = 60;

export function useIndexingList<Row>(
  fetchPage: () => Promise<PageResult<Row> | undefined>,
  isProcessing: (row: Row) => boolean
) {
  const rows: Ref<Row[]> = ref([]);
  const total = ref(0);
  const loading = ref(false);
  const loadError = ref(false);
  const pollingPaused = ref(false);
  const hasProcessing = computed(() => rows.value.some(isProcessing));
  const visibility = useDocumentVisibility();
  let active = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let remaining = POLL_LIMIT;
  let failures = 0;
  let requestSequence = 0;

  function schedulePolling() {
    clearTimeout(timer);
    if (!active || visibility.value !== "visible" || !hasProcessing.value) return;
    if (remaining <= 0 || failures >= 3) {
      pollingPaused.value = true;
      return;
    }
    timer = setTimeout(() => {
      remaining -= 1;
      void refresh(true);
    }, 2000);
  }

  async function refresh(background: boolean) {
    if (!active) return;
    clearTimeout(timer);
    if (!background) {
      remaining = POLL_LIMIT;
      failures = 0;
      pollingPaused.value = false;
      loading.value = true;
    }
    const sequence = ++requestSequence;
    try {
      const page = await fetchPage();
      if (sequence !== requestSequence) return;
      rows.value = page?.items || [];
      total.value = page?.total || 0;
      loadError.value = false;
      failures = 0;
      if (!hasProcessing.value) pollingPaused.value = false;
    } catch {
      if (sequence === requestSequence) {
        loadError.value = true;
        failures += 1;
      }
    } finally {
      if (sequence === requestSequence) {
        loading.value = false;
        schedulePolling();
      }
    }
  }

  onMounted(() => {
    active = true;
  });
  onActivated(() => {
    if (active) return;
    active = true;
    void refresh(true);
  });
  function deactivate() {
    active = false;
    requestSequence += 1;
    loading.value = false;
    clearTimeout(timer);
  }
  onDeactivated(deactivate);
  onBeforeUnmount(deactivate);
  watch(visibility, (state) => {
    if (state !== "visible") clearTimeout(timer);
    else void refresh(true);
  });

  return {
    rows,
    total,
    loading,
    loadError,
    pollingPaused,
    hasProcessing,
    isActive: () => active,
    loadData: () => refresh(false),
  };
}
