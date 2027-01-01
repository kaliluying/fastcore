<template>
  <section
    v-if="results.length"
    class="runtime-log-report"
    :aria-label="t('ai.runtimeLog.sectionAria')"
  >
    <p class="report-boundary">{{ t("ai.runtimeLog.boundary") }}</p>
    <article
      v-for="(result, index) in results"
      :key="result.query_index || index"
      class="query-card"
    >
      <header class="query-header">
        <strong>{{
          t("ai.runtimeLog.queryTitle", { index: result.query_index || index + 1 })
        }}</strong>
        <span v-if="result.truncated" class="query-warning">{{
          t("ai.runtimeLog.truncated")
        }}</span>
        <span v-else>{{ t("ai.runtimeLog.returned") }}</span>
      </header>
      <p v-if="result.query" class="query-filters">
        {{
          t("ai.runtimeLog.filters", {
            minutes: result.query.minutes,
            levels: result.query.levels.join(" / "),
          })
        }}
      </p>
      <dl v-if="result.query" class="query-identifiers">
        <template v-if="result.query.keyword">
          <dt>{{ t("ai.runtimeLog.keyword") }}</dt>
          <dd>{{ result.query.keyword }}</dd>
        </template>
        <template v-if="result.query.correlation_id">
          <dt>{{ t("ai.runtimeLog.correlationId") }}</dt>
          <dd>{{ result.query.correlation_id }}</dd>
        </template>
      </dl>
      <p class="query-counts">
        {{
          t("ai.runtimeLog.counts", {
            matched: result.matched_count,
            returned: result.returned_count,
          })
        }}
      </p>
      <p v-if="!result.returned_count" class="query-warning">
        {{ t("ai.runtimeLog.emptyWarning") }}
      </p>
      <p v-else-if="result.truncated" class="query-warning">
        {{ t("ai.runtimeLog.truncatedWarning") }}
      </p>
      <ul v-if="result.entries?.length" class="query-entries">
        <li v-for="(entry, entryIndex) in result.entries" :key="`${entry.timestamp}-${entryIndex}`">
          <span class="entry-meta">{{ formatTime(entry.timestamp) }} · {{ entry.level }}</span>
          <span class="entry-message">{{ entry.message }}</span>
        </li>
      </ul>
      <details class="query-details">
        <summary>{{ t("ai.runtimeLog.detailsSummary") }}</summary>
        <p>
          {{
            t("ai.runtimeLog.timeRange", {
              start: formatTime(result.start_time) || "",
              end: formatTime(result.end_time) || "",
            })
          }}
        </p>
        <p>{{ result.notice }}</p>
        <p v-if="result.scanned_files?.length">
          {{ t("ai.runtimeLog.scannedFiles", { files: result.scanned_files.join("、") }) }}
        </p>
      </details>
    </article>
  </section>
</template>

<script setup lang="ts">
import { t } from "@/locales";
import type { RuntimeLogResult } from "../types";

defineProps<{ results: RuntimeLogResult[] }>();

const formatTime = (value: string) => value.replace("T", " ").split(".")[0];
</script>

<style scoped lang="scss">
.runtime-log-report {
  display: grid;
  gap: 12px;
  margin-bottom: 16px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--fa-color-text);
  overflow-wrap: anywhere;
}

.report-boundary {
  margin: 0;
  color: var(--fa-color-text-muted);
}

.query-card {
  padding: 12px;
  background: var(--fa-color-surface);
  border: 1px solid var(--fa-color-border);
  border-radius: var(--fa-radius-control);

  p {
    margin: 8px 0 0;
  }
}

.query-header {
  display: flex;
  gap: 8px;
  justify-content: space-between;

  span {
    color: var(--fa-color-text-muted);
  }
}

.query-filters,
.query-details {
  color: var(--fa-color-text-muted);
}

.query-identifiers {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 4px 8px;
  margin: 8px 0;

  dt {
    color: var(--fa-color-text-muted);
  }

  dd {
    margin: 0;
  }
}

.query-counts {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.query-warning {
  font-weight: 600;
}

.query-entries {
  display: grid;
  gap: 6px;
  padding: 0;
  margin: 8px 0 0;
  list-style: none;

  li {
    display: grid;
    gap: 2px;
    padding: 6px 8px;
    background: var(--fa-glass-bg-inset);
    border: 1px solid var(--fa-glass-border);
    border-radius: 6px;
  }
}

.entry-meta {
  font-size: 11px;
  color: var(--fa-color-text-muted);
}

.entry-message {
  color: var(--fa-color-text);
  overflow-wrap: anywhere;
}

.query-details {
  margin-top: 12px;

  summary {
    cursor: pointer;
  }

  summary:focus-visible {
    outline: 2px solid var(--theme-color);
    outline-offset: 2px;
  }
}
</style>
