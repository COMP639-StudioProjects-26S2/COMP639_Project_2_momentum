// Run with: node tests/test_calendar_interactions.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../momentum/templates/time_entries/calendar.html'), 'utf8');
const slotCode = source.slice(source.indexOf('  const selectedSlot ='), source.indexOf('  const openEntryForm ='));
const updateCode = source.slice(source.indexOf('  const updateEntry ='), source.indexOf("  document.querySelectorAll('.calendar-entry-wrap-box').forEach"));
const context = vm.createContext({URLSearchParams, addMinutes: () => '2026-09-10T11:00', alert: () => {}, location: {reload: () => {}}});
vm.runInContext(slotCode + updateCode + '\nthis.selectedSlot = selectedSlot; this.updateEntry = updateEntry;', context);

async function run() {
  // Grabbing one hour below the top must still drop the top at 08:00.
  for (const gridStart of [0, 7]) {
    for (const viewportTop of [100, -250]) {
      const day = {dataset: {gridStart, pixelsHour: 44}, getBoundingClientRect: () => ({top: viewportTop})};
      const pointer = {clientY: viewportTop + (8 - gridStart) * 44 + 44};
      assert.equal(context.selectedSlot(day, pointer, 44).startMinutes, 480);
    }
  }
  context.fetch = async () => ({ok: false, json: async () => ({error: 'Overlap'})});
  const entry = {style: {height: '396px'}, dataset: {rescheduleUrl: '/time-entries/12/reschedule'}};
  await context.updateEntry(entry, '2026-09-10T08:00', 540);
  assert.equal(entry.style.height, '396px', 'Rejected move preserves nine-hour height');
  entry.style.height = '440px';
  await context.updateEntry(entry, '2026-09-10T08:00', 600, '396px');
  assert.equal(entry.style.height, '396px', 'Rejected resize restores original height');
  context.fetch = async () => { throw new Error('Network unavailable'); };
  entry.style.height = '440px';
  await context.updateEntry(entry, '2026-09-10T08:00', 600, '396px');
  assert.equal(entry.style.height, '396px', 'Network failure restores original height');
  console.log('Calendar interaction checks passed.');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
