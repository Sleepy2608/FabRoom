<script setup lang="ts">
import { storeToRefs } from 'pinia';
import { useI18n } from 'vue-i18n';
import { useUserStore } from '@/stores/user-store';

const { t } = useI18n();
const userStore = useUserStore();
const { authenticated: isAuthenticated } = storeToRefs(userStore);

const navItems = [
  { route: 'dashboard', i18nKey: 'calendar' },
  { route: 'availability', i18nKey: 'availability' },
  { route: 'bookings', i18nKey: 'bookings' },
  { route: 'settings', i18nKey: 'settings' },
];
</script>

<template>
  <footer class="fabroom-footer">
    <div class="fabroom-footer-inner">
      <div class="top-row">
        <div class="brand-lockup">
          <span class="brand-name">FabRoom</span>
          <span class="brand-sub">Innovation Center Room Booking</span>
        </div>

        <nav v-if="isAuthenticated" class="footer-nav">
          <router-link v-for="item in navItems" :key="item.route" :to="item.route">
            {{ t(`label.${item.i18nKey}`) }}
          </router-link>
        </nav>

        <nav v-else class="footer-nav">
          <a href="https://github.com/Sleepy2608/FabRoom" target="_blank" rel="noopener noreferrer">
            GitHub
          </a>
        </nav>
      </div>

      <div class="bottom-row">
        <span>FabRoom - Trung tâm Đổi mới Sáng tạo.</span>
        <a href="https://github.com/Sleepy2608/FabRoom" target="_blank" rel="noopener noreferrer">
          FabRoom Repository
        </a>
      </div>
    </div>
  </footer>
</template>

<style scoped>
@import '@/assets/styles/custom-media.pcss';

.fabroom-footer {
  width: 100%;
  background: #141821;
  color: #cbd5e1;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  padding: 2rem 1.5rem;
}

.fabroom-footer-inner {
  max-width: 1200px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 1.25rem;
}

.top-row {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 1rem;
}

.brand-lockup {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}

.brand-name {
  font-family: metropolis, Inter, sans-serif;
  font-size: 1.125rem;
  font-weight: 700;
  color: #f8fafc;
}

.brand-sub {
  font-size: 0.8125rem;
  color: #94a3b8;
}

.footer-nav {
  display: flex;
  flex-wrap: wrap;
  gap: 1.5rem;
  font-size: 0.8125rem;
  font-weight: 600;
  text-transform: uppercase;
}

.footer-nav a {
  color: #e2e8f0;
  text-decoration: none;
}

.footer-nav a:hover {
  color: #58c9ff;
}

.bottom-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 0.75rem;
  padding-top: 1rem;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  font-size: 0.75rem;
  color: #94a3b8;
}

.bottom-row a {
  color: #cbd5e1;
  text-decoration: underline;
}

@media (--md) {
  .top-row {
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
  }
}
</style>
