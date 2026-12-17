<template>
  <div class="host-manager-root">
    <FormDialog
      :model-value="showAddModal || showEditModal"
      :title="editingHost ? '编辑主机' : '添加主机'"
      icon="server"
      size="lg"
      @update:model-value="(v) => !v && closeModal()"
    >
      <form class="space-y-6" @submit.prevent="saveHost">
        <div>
          <h4 class="mb-3 border-b border-border pb-2 text-sm font-semibold text-muted-foreground">
            <AppIcon  name="server" class="mr-2" />主机信息
          </h4>
          <div class="grid gap-3 md:grid-cols-2">
            <div class="space-y-2">
              <Label>主机名称 <span class="text-red-600">*</span></Label>
              <Input v-model="hostForm.name" placeholder="例如：生产服务器" required />
            </div>
            <div class="space-y-2">
              <Label>主机地址 <span class="text-red-600">*</span></Label>
              <Input :readonly="!!editingHost?.relay_agent_id" v-model="hostForm.host" placeholder="例如：192.168.1.100" required />
            </div>
            <div class="space-y-2">
              <Label>SSH 端口 <span class="text-red-600">*</span></Label>
              <Input :readonly="!!editingHost?.relay_agent_id" v-model.number="hostForm.port" type="number" min="1" max="65535" required />
            </div>
            <div class="space-y-2 md:col-span-2">
              <Label>描述（可选）</Label>
              <Input v-model="hostForm.description" placeholder="请输入主机描述信息..." />
            </div>
          </div>
        </div>

        <div>
          <h4 class="mb-3 border-b border-border pb-2 text-sm font-semibold text-muted-foreground">
            <AppIcon  name="key" class="mr-2" />SSH 认证配置
          </h4>
          <UiTabs class="mb-4" v-model="authType" :items="[
        { value: 'password', label: '密码认证', icon: 'lock' },
        { value: 'key', label: '密钥认证', icon: 'key' }
      ]" />

          <div v-if="authType === 'password'" class="grid gap-3 md:grid-cols-2">
            <div class="space-y-2">
              <Label>SSH 用户名 <span class="text-red-600">*</span></Label>
              <Input v-model="hostForm.username" required />
            </div>
            <div class="space-y-2">
              <Label>SSH 密码 <span class="text-red-600">*</span></Label>
              <Input v-model="hostForm.password" type="password" :required="!editingHost" />
              <p v-if="editingHost?.has_password" class="text-xs text-muted-foreground">留空表示不修改密码</p>
            </div>
          </div>

          <div v-if="authType === 'key'" class="space-y-3">
            <div class="space-y-2">
              <Label>SSH 用户名 <span class="text-red-600">*</span></Label>
              <Input v-model="hostForm.username" required />
            </div>
            <div class="space-y-2">
              <Label>SSH 私钥 <span class="text-red-600">*</span></Label>
              <UiTextarea
                v-model="hostForm.private_key"
                class="min-h-[100px] w-full rounded-md border border-border px-3 py-2 font-mono text-xs"
                :required="!editingHost"
                placeholder="-----BEGIN RSA PRIVATE KEY-----"
              />
            </div>
            <div class="space-y-2">
              <Label>私钥密码（可选）</Label>
              <Input v-model="hostForm.key_password" type="password" />
            </div>
          </div>

          <div class="mt-4 border-t border-border pt-4">
            <p v-if="editingHost?.relay_agent_id" class="text-xs text-muted-foreground">该主机经 Agent 连接，地址已锁定。更新凭证后，请在主机卡片测试连接。</p>
            <Button v-else type="button" variant="outline" size="sm" :disabled="testingConnectionForm" @click="testConnectionFromForm">
              <AppIcon v-if="testingConnectionForm"  name="spinner" spin />
              <AppIcon v-else  name="plug" />
              {{ testingConnectionForm ?"测试中..." :"测试连接" }}
            </Button>
            <AlertBanner
              v-if="testResult"
              class="mt-2"
              :variant="testResult.success ? 'success' : 'danger'"
              :message="testResult.message + (testResult.success && testResult.docker_available ? ` (${testResult.docker_version})` : '')"
            />
          </div>
        </div>

      </form>
      <template #footer>
        <Button variant="secondary" size="sm" @click="closeModal">取消</Button>
        <Button size="sm" :disabled="saving || testingConnectionForm" @click="saveHost">
          <AppIcon v-if="saving"  name="spinner" spin />
          <AppIcon v-else  name="save" />
          {{ saving ?"保存中..." :"保存" }}
        </Button>
      </template>
    </FormDialog>

    <ResourceMemberPermissionDialog
      v-model="permissionDialogOpen"
      resource-type="agent_host"
      :resource-id="permissionTarget?.host_id || ''"
      :team-id="activeTeamId"
      :resource-name="permissionTarget?.name || ''"
    />
  </div>
</template>

<script>
import { toastSuccess, toastError, toastInfo, toastApiError } from "@/utils/notify";
import { showConfirm } from "@/composables/useConfirm";

import axios from "axios";
import FormDialog from "@/components/ui/dialog/FormDialog.vue";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import Label from "@/components/ui/label/Label.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import ResourceMemberPermissionDialog from "@/components/team/ResourceMemberPermissionDialog.vue";
import { useTeamStore } from "@/stores/team";

export default {
  name:"HostManager",
  components: {
    FormDialog,
    Button,
    Input,
    Label,
    AlertBanner,
    ResourceMemberPermissionDialog,
  },
  emits: ["changed"],
  data() {
    return {
      showAddModal: false,
      showEditModal: false,
      permissionDialogOpen: false,
      permissionTarget: null,
      editingHost: null,
      saving: false,
      testingConnectionForm: false,
      testResult: null,
      authType:"password",
      hostForm: {
        name:"",
        host:"",
        port: 22,
        username:"",
        password:"",
        private_key:"",
        key_password:"",
        docker_version: null,
        description:"",
      },
    };
  },
  computed: {
    activeTeamId() {
      return useTeamStore().activeTeamId ||"";
    },
  },
  methods: {
    closeModal() {
      this.showAddModal = false;
      this.showEditModal = false;
      this.editingHost = null;
      this.testResult = null;
      this.authType ="password";
      this.hostForm = {
        name:"",
        host:"",
        port: 22,
        username:"",
        password:"",
        private_key:"",
        key_password:"",
        docker_version: null,
        description:"",
      };
    },
    openResourcePermission(host) {
      this.permissionTarget = host;
      this.permissionDialogOpen = true;
    },
    editHost(host) {
      this.editingHost = host;
      this.showEditModal = true;
      this.hostForm = {
        name: host.name,
        host: host.host,
        port: host.port,
        username: host.username,
        password:"",
        private_key:"",
        key_password:"",
        docker_version: host.docker_version || null,
        description: host.description ||"",
      };
      this.authType = host.has_private_key ?"key" :"password";
      this.testResult = null;
    },
    async testConnectionFromForm() {
      if (!this.hostForm.host || !this.hostForm.username) {
        toastError("请先填写主机地址和用户名");
        return;
      }
      if (this.authType ==="password" && !this.hostForm.password) {
        toastError("请填写 SSH 密码");
        return;
      }
      if (this.authType ==="key" && !this.hostForm.private_key) {
        toastError("请填写 SSH 私钥");
        return;
      }
      this.testingConnectionForm = true;
      this.testResult = null;
      try {
        const res = await axios.post("/api/hosts/test-ssh", {
          host: this.hostForm.host,
          port: this.hostForm.port,
          username: this.hostForm.username,
          password: this.authType ==="password" ? this.hostForm.password : null,
          private_key: this.authType ==="key" ? this.hostForm.private_key : null,
          key_password: this.authType ==="key" ? this.hostForm.key_password : null,
        });
        this.testResult = res.data;
        if (this.testResult.success && this.testResult.docker_available && this.testResult.docker_version) {
          this.hostForm.docker_version = this.testResult.docker_version;
        }
      } catch (error) {
        this.testResult = {
          success: false,
          message: error.response?.data?.detail || error.message ||"测试连接失败",
        };
      } finally {
        this.testingConnectionForm = false;
      }
    },
    async testConnection(host) {
      try {
        const res = await axios.post(`/api/hosts/${host.host_id}/test-ssh`);
        if (res.data.success) {
          toastSuccess(`连接成功！\n${res.data.message}${res.data.docker_available ?"\nDocker:" + res.data.docker_version :"\nDocker 不可用"}`);
        } else {
          toastError(`连接失败：${res.data.message}`);
        }
        return res.data;
      } catch (error) {
        toastError("测试连接失败：" + (error.response?.data?.detail || error.message));
        return { success: false };
      }
    },
    async saveHost() {
      if (!this.hostForm.name || !this.hostForm.host || !this.hostForm.username) {
        toastError("请填写必填字段");
        return;
      }
      if (this.authType ==="password" && !this.hostForm.password && !this.editingHost) {
        toastError("请填写 SSH 密码");
        return;
      }
      if (this.authType ==="key" && !this.hostForm.private_key && !this.editingHost) {
        toastError("请填写 SSH 私钥");
        return;
      }
      this.saving = true;
      try {
        const hostData = {
          name: this.hostForm.name,
          host: this.hostForm.host,
          port: this.hostForm.port,
          username: this.hostForm.username,
        };
        if (this.hostForm.docker_version) hostData.docker_version = this.hostForm.docker_version;
        if (this.hostForm.description) hostData.description = this.hostForm.description;
        if (this.authType ==="password") {
          if (!this.editingHost) {
            hostData.password = this.hostForm.password;
            hostData.private_key = null;
            hostData.key_password = null;
          } else {
            if (this.hostForm.password) hostData.password = this.hostForm.password;
            if (this.editingHost.has_private_key) {
              hostData.private_key ="";
              hostData.key_password ="";
            }
          }
        } else if (!this.editingHost) {
          hostData.private_key = this.hostForm.private_key;
          hostData.key_password = this.hostForm.key_password || null;
          hostData.password = null;
        } else {
          if (this.hostForm.private_key) {
            hostData.private_key = this.hostForm.private_key;
            hostData.key_password = this.hostForm.key_password || null;
          }
          if (this.editingHost.has_password) hostData.password ="";
        }
        const res = this.editingHost
          ? await axios.put(`/api/hosts/${this.editingHost.host_id}`, hostData)
          : await axios.post("/api/hosts", hostData);
        if (res.data.success) {
          toastSuccess(this.editingHost ?"主机更新成功" :"主机添加成功");
          this.closeModal();
          this.$emit("changed");
        }
      } catch (error) {
        toastError("保存主机失败:" + (error.response?.data?.detail || error.message));
      } finally {
        this.saving = false;
      }
    },
    async deleteHost(host) {
      if (!(await showConfirm({ message: `确定要删除主机"${host.name}" 吗？`, danger: true }))) return;
      try {
        const res = await axios.delete(`/api/hosts/${host.host_id}`);
        if (res.data.success) {
          toastSuccess("主机已删除");
          this.$emit("changed");
        }
      } catch (error) {
        toastError("删除主机失败:" + (error.response?.data?.detail || error.message));
      }
    },
  },
};
</script>
