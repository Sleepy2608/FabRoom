<script setup lang="ts">
import { computed } from 'vue';
import { isDark } from '@/composables/useColourScheme';

export interface AppointmentLogoProps {
  forceDark?: boolean;
}
const props = withDefaults(defineProps<AppointmentLogoProps>(), { forceDark: false });

const dark = computed(() => props.forceDark || isDark.value);
</script>

<script lang="ts">
export default {
  name: 'AppointmentLogo',
};
</script>

<template>
  <span class="fabroom-brand" :class="{ dark }" role="img" aria-label="FabRoom">
    <svg
      width="28"
      height="28"
      viewBox="0 0 28 28"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
    >
      <rect
        x="2"
        y="4"
        width="24"
        height="22"
        rx="5"
        :stroke="dark ? '#58C9FF' : '#1373D9'"
        stroke-width="2"
        :fill="dark ? 'rgba(88, 201, 255, 0.14)' : 'rgba(19, 115, 217, 0.1)'"
      />
      <path
        d="M8 2V6M20 2V6M2 10H26"
        :stroke="dark ? '#58C9FF' : '#1373D9'"
        stroke-width="2"
        stroke-linecap="round"
      />
      <path
        d="M9 17.5L12.5 21L19.5 14"
        :stroke="dark ? '#58C9FF' : '#1373D9'"
        stroke-width="2.2"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
    <span class="fabroom-wordmark">FabRoom</span>
  </span>
</template>

<style scoped>
.fabroom-brand {
  display: inline-flex;
  align-items: center;
  gap: 0.55rem;
  color: #1373d9;
  font-family: metropolis, Inter, sans-serif;
  font-weight: 700;
  font-size: 1.25rem;
  letter-spacing: -0.02em;
  line-height: 1;
}

.fabroom-brand.dark {
  color: #fcfcfd;
}
</style>
