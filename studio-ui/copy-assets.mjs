import { cp } from 'node:fs/promises';

await cp(new URL('./node_modules/@excalidraw/excalidraw/dist/prod/fonts/', import.meta.url),
         new URL('./dist/assets/excalidraw/fonts/', import.meta.url), { recursive: true });
