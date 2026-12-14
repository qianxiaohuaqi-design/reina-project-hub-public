declare module 'frappe-gantt' {
  type FrappeTask = {
    id: string;
    name: string;
    start: string;
    end: string;
    progress: number;
    dependencies: string[];
  };
  export default class Gantt {
    constructor(root: HTMLElement, tasks: FrappeTask[], options: {
      view_mode: 'Day' | 'Week' | 'Month';
      readonly: boolean;
      popup: false;
      today_button: boolean;
      view_mode_select: boolean;
      infinite_padding: boolean;
      scroll_to: 'start';
      container_height: number;
    });
    protected bind_events(): void;
  }
}
