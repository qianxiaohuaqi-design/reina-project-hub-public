declare module 'katex' {
  export function renderToString(tex:string, options?:{displayMode?:boolean;throwOnError?:boolean;trust?:boolean;strict?:string;maxExpand?:number;maxSize?:number;output?:string}):string;
}
