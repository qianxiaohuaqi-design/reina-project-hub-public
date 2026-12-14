import { useLayoutEffect, useRef, useState } from 'react';
import { CaptureUpdateAction, Excalidraw, MainMenu, exportToBlob, exportToSvg } from '@excalidraw/excalidraw';
import type { ExcalidrawElement } from '@excalidraw/excalidraw/element/types';
import type { AppState, ExcalidrawImperativeAPI } from '@excalidraw/excalidraw/types';
import '@excalidraw/excalidraw/index.css';
import type { EditorProps } from '../editors';
import { downloadBlob, exportName } from './download';

const supported = new Set(['rectangle', 'diamond', 'ellipse', 'arrow', 'line', 'freedraw', 'text', 'frame']);
(window as Window & { EXCALIDRAW_ASSET_PATH?: string }).EXCALIDRAW_ASSET_PATH = '/studio/assets/excalidraw/';
const uiOptions = {
  tools: { image: false },
  canvasActions: { export: false as const, saveAsImage: false, loadScene: false, saveToActiveFile: false, toggleTheme: false },
};

function safeColor(value: unknown, fallback: string) {
  return typeof value === 'string' && (/^#[\da-f]{3,8}$/i.test(value) || value === 'transparent') ? value : fallback;
}

function safeElements(values: readonly ExcalidrawElement[]) {
  const allowed = values.filter((item) => item && typeof item.id === 'string' && supported.has(item.type));
  if (allowed.length === values.length && allowed.every((item) => !item.link
    && item.strokeColor === safeColor(item.strokeColor, '#1e1e1e')
    && item.backgroundColor === safeColor(item.backgroundColor, 'transparent'))) return values;
  return allowed.map((item) => ({
    ...item, link: null,
    strokeColor: safeColor(item.strokeColor, '#1e1e1e'),
    backgroundColor: safeColor(item.backgroundColor, 'transparent'),
  }));
}

function sceneData(content: unknown) {
  const scene = content as { elements?: ExcalidrawElement[]; appState?: Partial<AppState> } | null;
  return {
    elements: safeElements(Array.isArray(scene?.elements) ? scene.elements : []),
    appState: { viewBackgroundColor: safeColor(scene?.appState?.viewBackgroundColor, '#ffffff') },
  };
}

export default function BoardEditor({ entry, onChange }: EditorProps) {
  const [initial] = useState(() => sceneData(entry.content));
  const [api, setApi] = useState<ExcalidrawImperativeAPI | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [canExport, setCanExport] = useState(false);
  const applied = useRef({ content: entry.content, scene: JSON.stringify(initial) });
  const latestChange = useRef(onChange);
  const live = useRef(true);

  useLayoutEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);

  useLayoutEffect(() => {
    latestChange.current = onChange;
    if (!api || applied.current.content === entry.content) return;
    const scene = sceneData(entry.content);
    const serialized = JSON.stringify(scene);
    if (applied.current.scene !== serialized) {
      applied.current = { content: entry.content, scene: serialized };
      api.updateScene({ ...scene, captureUpdate: CaptureUpdateAction.NEVER });
    } else {
      applied.current.content = entry.content;
    }
  }, [api, entry.content, onChange]);

  async function exportBoard(format: 'svg' | 'png') {
    if (!api || busy) return;
    setBusy(true);
    setError('');
    try {
      const elements = safeElements(api.getSceneElements());
      if (!elements.length) return;
      const appState = {
        viewBackgroundColor: safeColor(api.getAppState().viewBackgroundColor, '#ffffff'),
        exportBackground: true,
      };
      const args = { elements, appState, files: null };
      const result = format === 'svg'
        ? new Blob([new XMLSerializer().serializeToString(await exportToSvg(args))], { type: 'image/svg+xml;charset=utf-8' })
        : await exportToBlob({
          ...args,
          mimeType: 'image/png',
          getDimensions: (width: number, height: number) => {
            const scale = Math.min(2, 4096 / Math.max(width, height));
            return { width: Math.max(1, Math.floor(width * scale)), height: Math.max(1, Math.floor(height * scale)), scale };
          },
        });
      downloadBlob(exportName(entry.name, format), result);
    } catch {
      setError('白板导出失败。');
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="sa-tools">
        <button type="button" disabled={!canExport || busy} onClick={() => void exportBoard('svg')}>SVG</button>
        <button type="button" disabled={!canExport || busy} onClick={() => void exportBoard('png')}>PNG</button>
      </div>
      {error && <p role="alert" className="sa-notice">{error}</p>}
      <div className="sa-canvas sa-board"
        onDragOverCapture={(event) => event.preventDefault()}
        onDropCapture={(event) => { event.preventDefault(); event.stopPropagation(); }}
        onPasteCapture={(event) => {
          if (event.clipboardData.files.length) { event.preventDefault(); event.stopPropagation(); }
        }}
        onClickCapture={(event) => {
          const link = event.target instanceof Element && event.target.closest('a[href]');
          if (link) { event.preventDefault(); event.stopPropagation(); }
        }}>
        <Excalidraw
          initialData={{ ...initial, scrollToContent: true }}
          excalidrawAPI={setApi}
          langCode="zh-CN"
          UIOptions={uiOptions}
          aiEnabled={false}
          validateEmbeddable={() => false}
          renderEmbeddable={() => null}
          onLinkOpen={(_element, event) => event.preventDefault()}
          onPaste={(data, event) => {
            const pastedImage = event?.clipboardData?.files.length || Object.keys(data.files ?? {}).length;
            // Mermaid's paste path can create image elements before scene validation.
            const diagram = /^(?:\s*%%[^\n]*\n)*\s*(flowchart|graph|sequenceDiagram|classDiagram|stateDiagram|erDiagram|journey|gantt|pie|mindmap|timeline|gitGraph|quadrantChart|xychart|sankey|block|packet|architecture|kanban|requirementDiagram|C4\w*)\b/i;
            return !pastedImage && !(data.elements && safeElements(data.elements) !== data.elements)
              && !(data.text && diagram.test(data.text));
          }}
          onChange={(elements, state) => {
            if (!live.current || state.isLoading) return;
            const allowed = safeElements(elements);
            if (allowed !== elements && api) queueMicrotask(() => {
              if (!live.current) return;
              const current = api.getSceneElementsIncludingDeleted();
              const clean = safeElements(current);
              if (clean !== current) api.updateScene({ elements: clean, captureUpdate: CaptureUpdateAction.NEVER });
            });
            const visible = allowed.filter((item) => !item.isDeleted);
            setCanExport(visible.length > 0);
            const scene = { elements: visible, appState: { viewBackgroundColor: safeColor(state.viewBackgroundColor, '#ffffff') } };
            const serialized = JSON.stringify(scene);
            if (serialized === applied.current.scene) return;
            applied.current.scene = serialized;
            latestChange.current(scene);
          }}
        >
          <MainMenu>
            <MainMenu.DefaultItems.ClearCanvas />
            <MainMenu.DefaultItems.ChangeCanvasBackground />
          </MainMenu>
        </Excalidraw>
      </div>
    </>
  );
}
