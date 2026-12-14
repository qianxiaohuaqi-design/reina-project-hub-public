export type EntryKind = 'note' | 'sheet' | 'mind' | 'flow' | 'gantt' | 'chart' | 'board' | 'folder' | 'idea';

export interface Entry {
  id: string;
  parent_id: string | null;
  kind: EntryKind;
  name: string;
  project_id: number | null;
  content: any;
  revision: number;
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
  favorite: boolean;
  references: string[];
}

export interface Project {
  id: number;
  name: string;
}

export interface EntryVersion {
  revision: number;
  created_at: string;
}

export interface Attachment {
  id: string;
  name: string;
  content_type: string;
  size: number;
}
