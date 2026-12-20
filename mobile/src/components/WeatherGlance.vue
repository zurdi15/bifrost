<script setup lang="ts">
import { Cloud, CloudRain, CloudSnow, Sun } from '@lucide/vue';
import { computed, onMounted, onScopeDispose, ref } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../api/hub';
import type { WeatherData } from '../api/extra';

/**
 * The web's top-bar weather: the hub's weather widget when one is set up (that is where the
 * location lives), else the widget's default place. Hidden while it has nothing to say.
 */
const DEFAULT = { lat: 40.42, lon: -3.7 };
const { t } = useI18n();
const data = ref<WeatherData | null>(null);
let widgetId: number | null | undefined;

async function load() {
  try {
    if (widgetId === undefined)
      widgetId = (await hub.widgets()).find((w) => w.type === 'weather')?.id ?? null;
    const answer =
      widgetId !== null
        ? await hub.widgetData<{ data: WeatherData }>(widgetId)
        : await hub.weather(DEFAULT.lat, DEFAULT.lon);
    data.value = answer.data;
  } catch {
    data.value = null;
    widgetId = undefined;
  }
}
onMounted(load);
const timer = setInterval(load, 10 * 60 * 1000);
onScopeDispose(() => clearInterval(timer));

const glyph = computed(() => {
  const code = data.value?.weather_code ?? -1;
  if (code === 0) return Sun;
  if (code >= 0 && code <= 3) return Cloud;
  if ((code >= 71 && code <= 77) || code === 85 || code === 86) return CloudSnow;
  if (code >= 51) return CloudRain;
  return Cloud;
});
const n = (v: number | null | undefined) => (v === null || v === undefined ? '–' : v.toFixed(0));
</script>

<template>
  <div
    v-if="data"
    class="flex items-center gap-3 text-sm text-ink-muted"
    :aria-label="t('panel.weather')"
  >
    <component :is="glyph" class="size-6 text-accent" aria-hidden="true" />
    <span class="au-metric text-xl text-ink">{{ n(data.temp) }}°</span>
    <span class="au-metric">↑{{ n(data.temp_max) }}° ↓{{ n(data.temp_min) }}°</span>
    <span class="au-metric ms-auto">{{ n(data.humidity_pct) }}% · {{ n(data.wind_kmh) }} km/h</span>
  </div>
</template>
