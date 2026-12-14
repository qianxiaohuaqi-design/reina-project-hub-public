import { lazy, Suspense } from 'react';
import type { Entry } from './types';
import './editors/editors.css';

const Markdown = lazy(() => import('./editors/markdown'));
const Sheet = lazy(() => import('./editors/sheet'));
const Diagram = lazy(() => import('./editors/diagram'));
const Board = lazy(() => {
  Object.assign(window, { EXCALIDRAW_ASSET_PATH: '/studio/assets/excalidraw/' });
  return import('./editors/board');
});
const Gantt = lazy(() => import('./editors/gantt'));
const Chart = lazy(() => import('./editors/chart'));

const adapters = {
  note: Markdown, idea: Markdown, sheet: Sheet, mind: Diagram, flow: Diagram,
  board: Board, gantt: Gantt, chart: Chart,
};

export interface EditorProps {
  entry: Entry;
  entries: readonly Entry[];
  onChange: (content: unknown) => void;
  onOpenEntry?: (entry: Entry) => void;
}

export default function Editor(props: EditorProps) {
  const { entry } = props;
  if (entry.kind === 'folder') return null;
  const Adapter = adapters[entry.kind];

  return (
    <div className="studio-adapter">
      <Suspense fallback={<p role="status" className="sa-empty">正在加载编辑器…</p>}>
        <Adapter key={`${entry.kind}:${entry.id}`} {...props} />
      </Suspense>
    </div>
  );
}
