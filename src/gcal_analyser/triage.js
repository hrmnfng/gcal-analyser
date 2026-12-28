const payload = JSON.parse(
  document.querySelector('#triage-data').textContent
);
const categories = JSON.parse(
  document.querySelector('#triage-categories').textContent
);
const entries = payload.entries;
const months = payload.months;
const tbody = document.querySelector('#rows');
const monthGrid = document.querySelector('#months');
const yearPicker = document.querySelector('#years');
const monthHeading = document.querySelector('#month-heading');
const monthEmpty = document.querySelector('#month-empty');
const changedCategories = new Set();
const assignments = new Map(
  entries.map((entry) => [entry.event_key, entry.initial_category || ''])
);
const excluded = new Set();
const monthNames = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December'
];
const years = [...new Set(months.map((month) => month.slice(0, 4)))];
let activeYear = years[years.length - 1] || String(new Date().getFullYear());
let activeMonth = '';

function clearElement(element) {
  while (element.firstChild) element.removeChild(element.firstChild);
}

function formatDuration(minutes) {
  if (!minutes) return 'All day / not timed';
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const parts = [];
  if (hours) parts.push(`${hours} hour${hours === 1 ? '' : 's'}`);
  if (rest || !hours) parts.push(`${rest} minute${rest === 1 ? '' : 's'}`);
  return parts.join(' ');
}

function entriesForMonth(month) {
  return entries
    .map((entry) => ({
      ...entry,
      monthOccurrences: entry.occurrences.filter(
        (occurrence) => occurrence.month === month
      )
    }))
    .filter((entry) => entry.monthOccurrences.length)
    .sort((left, right) => {
      const leftStart = left.monthOccurrences[0].sort;
      const rightStart = right.monthOccurrences[0].sort;
      return leftStart.localeCompare(rightStart) ||
        left.event_key.localeCompare(right.event_key);
    });
}

function statusText(entry) {
  if (excluded.has(entry.event_key)) {
    return 'Excluded from analysis';
  }
  const selection = assignments.get(entry.event_key);
  if (!selection) {
    return 'Choose category… · omitted from summary on proceed';
  }
  if (selection !== entry.suggested_category) {
    const category = categories.find((item) => item.value === selection);
    return `Manual selection: ${category ? category.label : selection}`;
  }
  if (entry.source === 'rule') {
    return `Auto rule: ${entry.suggested_label} · confirm or change`;
  }
  if (entry.source === 'override') {
    return `Saved manual category: ${entry.suggested_label}`;
  }
  return 'Category selected';
}

function renderMonth(month) {
  activeMonth = month;
  const [year, monthNumber] = month.split('-');
  const monthEntries = entriesForMonth(month);
  monthHeading.textContent = `${monthNames[Number(monthNumber) - 1]} ${year}`;
  clearElement(tbody);
  monthEmpty.hidden = monthEntries.length > 0;

  for (const entry of monthEntries) {
    const row = document.createElement('tr');
    const isExcluded = excluded.has(entry.event_key);
    row.classList.toggle('excluded-row', isExcluded);
    row.classList.toggle(
      'needs-category',
      !isExcluded && !assignments.get(entry.event_key)
    );

    const title = document.createElement('td');
    title.className = 'title';
    title.textContent = entry.title;

    const status = document.createElement('small');
    status.textContent = statusText(entry);
    title.append(status);

    const dates = document.createElement('td');
    dates.className = 'dates';
    for (const occurrence of entry.monthOccurrences) {
      const stamp = document.createElement('div');
      stamp.textContent = occurrence.label;
      dates.append(stamp);
    }

    const average = document.createElement('td');
    average.textContent = entry.all_day
      ? 'All day / not timed'
      : formatDuration(entry.average_minutes);

    const series = document.createElement('td');
    series.textContent = entry.recurring ? 'Yes' : 'No';

    const excludeCell = document.createElement('td');
    const excludeCheckbox = document.createElement('input');
    excludeCheckbox.type = 'checkbox';
    excludeCheckbox.className = 'exclude-control';
    excludeCheckbox.checked = isExcluded;
    excludeCheckbox.setAttribute(
      'aria-label', `Exclude ${entry.title} from analysis`
    );

    const categoryCell = document.createElement('td');
    const select = document.createElement('select');
    select.dataset.eventKey = entry.event_key;
    select.setAttribute('aria-label', `Category for ${entry.title}`);
    select.disabled = isExcluded;

    const blank = document.createElement('option');
    blank.value = '';
    blank.textContent = 'Choose category…';
    select.append(blank);

    for (const category of categories) {
      const option = document.createElement('option');
      option.value = category.value;
      option.textContent = category.label;
      option.selected = assignments.get(entry.event_key) === category.value;
      select.append(option);
    }
    select.value = assignments.get(entry.event_key) || '';
    select.classList.toggle('needs-review', !select.value && !isExcluded);

    excludeCheckbox.addEventListener('change', () => {
      if (excludeCheckbox.checked) {
        excluded.add(entry.event_key);
      } else {
        excluded.delete(entry.event_key);
      }
      select.disabled = excludeCheckbox.checked;
      row.classList.toggle('excluded-row', excludeCheckbox.checked);
      row.classList.toggle(
        'needs-category',
        !excludeCheckbox.checked && !assignments.get(entry.event_key)
      );
      select.classList.toggle(
        'needs-review',
        !excludeCheckbox.checked && !assignments.get(entry.event_key)
      );
      status.textContent = statusText(entry);
      renderMonthCards(activeYear);
      updateProgress();
    });

    select.addEventListener('change', () => {
      assignments.set(entry.event_key, select.value);
      excluded.delete(entry.event_key);
      excludeCheckbox.checked = false;
      select.disabled = false;
      select.classList.toggle('needs-review', !select.value);
      row.classList.toggle('needs-category', !select.value);
      if (select.value === (entry.suggested_category || '')) {
        changedCategories.delete(entry.event_key);
      } else {
        changedCategories.add(entry.event_key);
      }
      row.classList.toggle('excluded-row', excludeCheckbox.checked);
      status.textContent = statusText(entry);
      renderMonthCards(activeYear);
      updateProgress();
    });

    excludeCell.append(excludeCheckbox);
    categoryCell.append(select);
    row.append(title, dates, average, series, excludeCell, categoryCell);
    tbody.append(row);
  }
}

function renderMonthCards(year) {
  activeYear = year;
  clearElement(monthGrid);
  for (let monthNumber = 1; monthNumber <= 12; monthNumber += 1) {
    const month = `${year}-${String(monthNumber).padStart(2, '0')}`;
    const monthEntries = entriesForMonth(month);
    const reviewed = monthEntries.filter(
      (entry) => assignments.get(entry.event_key) ||
        excluded.has(entry.event_key)
    ).length;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'month-card';
    button.setAttribute('aria-pressed', String(month === activeMonth));
    const name = document.createElement('strong');
    name.textContent = monthNames[monthNumber - 1];
    const count = document.createElement('span');
    count.textContent = monthEntries.length
      ? `${reviewed} of ${monthEntries.length} event types processed`
      : 'No event types';
    button.append(name, count);
    button.addEventListener('click', () => {
      renderMonth(month);
      renderMonthCards(year);
    });
    monthGrid.append(button);
  }
}

function updateProgress() {
  const processed = entries.filter(
    (entry) => assignments.get(entry.event_key) ||
      excluded.has(entry.event_key)
  ).length;
  document.querySelector('#progress').textContent =
    `${processed} of ${entries.length} event types processed or excluded`;
}

for (const year of years) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = year;
  button.setAttribute('aria-pressed', String(year === activeYear));
  button.addEventListener('click', () => {
    activeYear = year;
    activeMonth = '';
    renderMonthCards(year);
    const firstMonth = months.find((month) => month.startsWith(year));
    if (firstMonth) renderMonth(firstMonth);
    for (const yearButton of yearPicker.querySelectorAll('button')) {
      yearButton.setAttribute(
        'aria-pressed', String(yearButton.textContent === year)
      );
    }
  });
  yearPicker.append(button);
}

if (!years.includes(activeYear)) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = activeYear;
  button.setAttribute('aria-pressed', 'true');
  yearPicker.append(button);
  months.push(...Array.from({length: 12}, (_, index) =>
    `${activeYear}-${String(index + 1).padStart(2, '0')}`
  ));
}
renderMonthCards(activeYear);
const initialMonth = months.find((month) => month.startsWith(activeYear));
if (initialMonth) renderMonth(initialMonth);
updateProgress();

document.querySelector('#proceed').addEventListener('click', async () => {
  const button = document.querySelector('#proceed');
  const finalExcluded = new Set([
    ...excluded,
    ...entries
      .filter((entry) => !assignments.get(entry.event_key))
      .map((entry) => entry.event_key),
  ]);
  button.disabled = true;
  button.textContent = 'Preparing summary…';
  document.querySelector('#progress').textContent =
    'Sending reviewed choices to the analysis service…';
  const controller = typeof AbortController === 'function'
    ? new AbortController()
    : null;
  const timeout = controller
    ? window.setTimeout(() => controller.abort(), 120000)
    : null;
  try {
    const response = await fetch('/complete', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      signal: controller ? controller.signal : undefined,
      body: JSON.stringify({
        year: payload.year,
        config: payload.config,
        categories: Object.fromEntries(assignments),
        excluded: [...finalExcluded],
        changed: [...changedCategories],
      })
    });
    if (!response.ok) throw new Error(await response.text());
    const contentType = response.headers.get('Content-Type') || '';
    if (contentType.includes('text/html')) {
      document.open();
      document.write(await response.text());
      document.close();
      return;
    }
    document.querySelector('#progress').textContent =
      'Review saved. The summary is being generated; you can close this page.';
    button.textContent = 'Summary started';
  } catch (error) {
    button.disabled = false;
    button.textContent = 'Proceed to summary analysis';
    const message = error.name === 'AbortError'
      ? 'The request timed out. Your choices are preserved; try again.'
      : error.message;
    document.querySelector('#progress').textContent =
      `Could not continue: ${message}`;
  } finally {
    window.clearTimeout(timeout);
  }
});
