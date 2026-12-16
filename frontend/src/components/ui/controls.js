import UiDialog from './dialog/BaseDialog.vue';
import UiDropdown from './dropdown/DropdownMenu.vue';
import UiMenuItem from './dropdown/DropdownMenuItem.vue';
import UiTabs from './tabs/Tabs.vue';
import UiButton from './button/Button.vue';
import UiCheckbox from './checkbox/Checkbox.vue';
import UiInput from './input/Input.vue';
import UiLabel from './label/Label.vue';
import UiNativeSelect from './select/NativeSelect.vue';
import UiTable from './table/Table.vue';
import UiTableBody from './table/TableBody.vue';
import UiTableCell from './table/TableCell.vue';
import UiTableHead from './table/TableHead.vue';
import UiTableHeader from './table/TableHeader.vue';
import UiTableRow from './table/TableRow.vue';
import UiTextarea from './textarea/Textarea.vue';

export function installControls(app) {
  const controls = { UiDropdown, UiMenuItem, UiTabs, UiDialog, UiButton, UiCheckbox, UiInput, UiLabel, UiNativeSelect, UiTable, UiTableBody, UiTableCell, UiTableHead, UiTableHeader, UiTableRow, UiTextarea };
  for (const [name, component] of Object.entries(controls)) app.component(name, component);
}
