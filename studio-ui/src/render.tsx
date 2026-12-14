import { createRoot } from 'react-dom/client';
import Editor from './editors';
import type { Entry } from './types';
import './studio.css';
import './render.css';

const root = createRoot(document.getElementById('render-root')!);

// The isolated browser supplies one already-authorized file and dependency snapshots.
// This page has no data-fetching or session logic.
Object.assign(window, {
  renderStudioExport: (entry: Entry, entries: Entry[]) => root.render(
    <Editor entry={entry} entries={entries} onChange={() => {}} />,
  ),
});
