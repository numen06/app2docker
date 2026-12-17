<template>
  <section class="min-w-0">
    <AlertBanner :message="error" class="mb-3" />
    <AlertBanner :message="success" variant="success" class="mb-3" />
    <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
      <h4 class="flex items-center gap-2 text-sm font-semibold text-foreground">
        <AppIcon name="fingerprint" class="text-primary" />
        唯一证书凭证
      </h4>
      <Button size="sm" type="button" @click="showCredentialForm = !showCredentialForm">
        <AppIcon name="plus" /> 上传公钥
      </Button>
    </div>
    <p class="mb-3 text-xs text-muted-foreground">
      上传本机 SSH 公钥（.pub），私钥只保留在本机。同一公钥只能绑定一个账号。
    </p>

    <Card v-if="showCredentialForm" class="mb-4">
      <CardContent class="space-y-3 p-4">
        <div class="space-y-2">
          <Label>名称</Label>
          <Input v-model="newCredential.name" placeholder="例如：办公电脑" maxlength="255" />
        </div>
        <div class="space-y-2">
          <Label>SSH 公钥</Label>
          <UiInput type="file" accept=".pub,.pem,text/plain" class="block w-full text-sm" @change="readPublicKeyFile" />
          <UiTextarea
            v-model="newCredential.publicKey"
            rows="3"
            class="w-full rounded-md border border-border px-3 py-2 font-mono text-xs"
            placeholder="ssh-ed25519 AAAA..."
          />
        </div>
        <div class="space-y-2">
          <Label>过期时间（可选）</Label>
          <Input v-model="newCredential.expiresAt" type="datetime-local" />
        </div>
        <Button
          size="sm"
          type="button"
          :disabled="creatingCredential || !newCredential.name.trim() || !newCredential.publicKey.trim()"
          @click="createCredential"
        >
          <AppIcon v-if="creatingCredential" name="spinner" spin />
          绑定到当前账号
        </Button>
      </CardContent>
    </Card>

    <div v-if="credentialsLoading" class="flex items-center gap-2 py-4 text-sm text-muted-foreground">
      <AppIcon name="spinner" spin /> 加载中…
    </div>
    <EmptyState v-else-if="credentials.length === 0" message="暂无证书凭证" icon="fingerprint" />
    <Table v-else stacked min-width-class="table-fixed [overflow-wrap:anywhere]" class="mb-6">
      <TableHeader>
        <TableRow>
          <TableHead>名称</TableHead>
          <TableHead>凭证 ID</TableHead>
          <TableHead>唯一指纹</TableHead>
          <TableHead>状态</TableHead>
          <TableHead>最后使用</TableHead>
          <TableHead class="text-end">操作</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        <TableRow v-for="item in credentials" :key="item.credential_id">
          <TableCell data-label="名称">{{ item.name }}</TableCell>
          <TableCell data-label="凭证 ID"><code class="text-xs">{{ item.credential_id }}</code></TableCell>
          <TableCell data-label="唯一指纹"><code class="text-xs">{{ item.fingerprint }}</code></TableCell>
          <TableCell data-label="状态">
            <Badge :variant="item.enabled ? 'success' : 'default'">{{ item.enabled ? "启用" : "禁用" }}</Badge>
          </TableCell>
          <TableCell data-label="最后使用">{{ formatTime(item.last_used_at) }}</TableCell>
          <TableCell data-label="操作" class="text-end">
            <div class="flex flex-wrap justify-end gap-1">
              <Button variant="outline" size="sm" type="button" @click="toggleCredential(item.credential_id)">
                {{ item.enabled ? "禁用" : "启用" }}
              </Button>
              <Button variant="destructive" size="sm" type="button" @click="removeCredential(item.credential_id)">删除</Button>
            </div>
          </TableCell>
        </TableRow>
      </TableBody>
    </Table>

    <div class="my-5 border-t border-border"></div>
    <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
      <h4 class="flex items-center gap-2 text-sm font-semibold text-foreground">
        <AppIcon  name="fingerprint" class="text-primary" />
        API Key（可选）
      </h4>
      <Button
        size="sm"
        type="button"
        :disabled="appKeysLoading"
        @click="showCreateForm = !showCreateForm"
      >
        <AppIcon  name="plus" />
        创建 API Key
      </Button>
    </div>

    <Card v-if="showCreateForm" class="mb-4">
      <CardContent class="space-y-3 p-4">
        <div class="space-y-2">
          <Label>名称</Label>
          <Input
            v-model="newAppKey.name"
            placeholder="例如：CI 调用密钥"
            maxlength="255"
          />
        </div>
        <div class="space-y-2">
          <Label>过期时间（可选）</Label>
          <Input v-model="newAppKey.expiresAt" type="datetime-local" />
        </div>
        <Button
          size="sm"
          type="button"
          :disabled="creatingAppKey || !newAppKey.name.trim()"
          @click="createAppKey"
        >
          <AppIcon v-if="creatingAppKey"  name="spinner" spin />
          生成密钥
        </Button>
      </CardContent>
    </Card>

    <AlertBanner
      v-if="createdAppKey" class="[overflow-wrap:anywhere]"
      :message="`请立即复制，该密钥仅展示一次：${createdAppKey}`"
      variant="warning"
    />

    <div
      v-if="appKeysLoading"
      class="flex items-center gap-2 py-6 text-sm text-muted-foreground"
    >
      <AppIcon  name="spinner" spin />
      加载中…
    </div>
    <EmptyState v-else-if="appKeys.length === 0" message="暂无 API 密钥" icon="fingerprint" />
    <Table v-else stacked min-width-class="table-fixed [overflow-wrap:anywhere]">
        <TableHeader>
          <TableRow>
            <TableHead>名称</TableHead>
            <TableHead>前缀</TableHead>
            <TableHead>状态</TableHead>
            <TableHead>最后使用</TableHead>
            <TableHead>过期时间</TableHead>
            <TableHead class="text-end">操作</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow v-for="item in appKeys" :key="item.key_id">
            <TableCell data-label="名称">{{ item.name }}</TableCell>
            <TableCell data-label="前缀">
              <code class="rounded bg-muted px-1 text-xs">{{ item.key_prefix }}</code>
            </TableCell>
            <TableCell data-label="状态">
              <Badge :variant="item.enabled ? 'success' : 'default'">
                {{ item.enabled ?"启用" :"禁用" }}
              </Badge>
            </TableCell>
            <TableCell data-label="最后使用" class="text-muted-foreground">{{ formatTime(item.last_used_at) }}</TableCell>
            <TableCell data-label="过期时间" class="text-muted-foreground">{{ formatTime(item.expires_at) }}</TableCell>
            <TableCell data-label="操作" class="text-end">
              <div class="flex flex-wrap justify-end gap-1">
                <Button
                  variant="outline"
                  size="sm"
                  type="button"
                  @click="toggleAppKey(item.key_id)"
                >
                  {{ item.enabled ?"禁用" :"启用" }}
                </Button>
                <Button
                  variant="destructive"
                  size="sm"
                  type="button"
                  @click="removeAppKey(item.key_id)"
                >
                  删除
                </Button>
              </div>
            </TableCell>
          </TableRow>
        </TableBody>
    </Table>
  </section>
</template>

<script setup>
import { showConfirm } from "@/composables/useConfirm";

import { onMounted, ref } from "vue";
import axios from "axios";
import EmptyState from "@/components/ui/EmptyState.vue";
import AlertBanner from "@/components/ui/AlertBanner.vue";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import Label from "@/components/ui/label/Label.vue";
import { Badge } from "@/components/ui/badge";
import Card from "@/components/ui/card/Card.vue";
import CardContent from "@/components/ui/card/CardContent.vue";
import Table from "@/components/ui/table/Table.vue";
import TableHeader from "@/components/ui/table/TableHeader.vue";
import TableBody from "@/components/ui/table/TableBody.vue";
import TableRow from "@/components/ui/table/TableRow.vue";
import TableHead from "@/components/ui/table/TableHead.vue";
import TableCell from "@/components/ui/table/TableCell.vue";

const error = ref("");
const success = ref("");
const appKeys = ref([]);
const appKeysLoading = ref(false);
const credentials = ref([]);
const credentialsLoading = ref(false);
const showCredentialForm = ref(false);
const creatingCredential = ref(false);
const newCredential = ref({ name:"", publicKey:"", expiresAt:"" });
const showCreateForm = ref(false);
const creatingAppKey = ref(false);
const createdAppKey = ref("");
const newAppKey = ref({
  name:"",
  expiresAt:"",
});

onMounted(() => {
  loadCredentials();
  loadAppKeys();
});

function formatTime(value) {
  if (!value) return"—";
  try {
    return new Date(value).toLocaleString("zh-CN");
  } catch {
    return value;
  }
}

async function loadAppKeys() {
  appKeysLoading.value = true;
  error.value ="";
  try {
    const res = await axios.get("/api/user/api-keys");
    appKeys.value = res.data?.api_keys || [];
  } catch (err) {
    error.value = err.response?.data?.detail || err.message ||"加载 API 密钥失败";
  } finally {
    appKeysLoading.value = false;
  }
}

async function createAppKey() {
  if (!newAppKey.value.name.trim()) return;
  creatingAppKey.value = true;
  error.value ="";
  success.value ="";
  try {
    const payload = { name: newAppKey.value.name.trim() };
    if (newAppKey.value.expiresAt) {
      payload.expires_at = new Date(newAppKey.value.expiresAt).toISOString();
    }
    const res = await axios.post("/api/user/api-keys", payload);
    createdAppKey.value = res.data?.api_key ||"";
    success.value ="API 密钥创建成功";
    newAppKey.value = { name:"", expiresAt:"" };
    showCreateForm.value = false;
    await loadAppKeys();
  } catch (err) {
    error.value = err.response?.data?.detail || err.message ||"创建 API 密钥失败";
  } finally {
    creatingAppKey.value = false;
  }
}

async function toggleAppKey(keyId) {
  error.value ="";
  success.value ="";
  try {
    await axios.put(`/api/user/api-keys/${keyId}/toggle`);
    success.value ="API 密钥状态已更新";
    await loadAppKeys();
  } catch (err) {
    error.value = err.response?.data?.detail || err.message ||"更新 API 密钥状态失败";
  }
}

async function removeAppKey(keyId) {
  if (!(await showConfirm({ message:"确定删除该 API 密钥吗？删除后不可恢复。", danger: true }))) return;
  error.value ="";
  success.value ="";
  try {
    await axios.delete(`/api/user/api-keys/${keyId}`);
    success.value ="API 密钥已删除";
    await loadAppKeys();
  } catch (err) {
    error.value = err.response?.data?.detail || err.message ||"删除 API 密钥失败";
  }
}

async function loadCredentials() {
  credentialsLoading.value = true;
  try {
    const res = await axios.get("/api/user/cli-credentials");
    credentials.value = res.data?.credentials || [];
  } catch (err) {
    error.value = err.response?.data?.detail || err.message ||"加载证书凭证失败";
  } finally {
    credentialsLoading.value = false;
  }
}

async function readPublicKeyFile(event) {
  const file = event.target.files?.[0];
  if (file) newCredential.value.publicKey = await file.text();
}

async function createCredential() {
  creatingCredential.value = true;
  error.value ="";
  try {
    const payload = {
      name: newCredential.value.name.trim(),
      public_key: newCredential.value.publicKey.trim(),
    };
    if (newCredential.value.expiresAt) {
      payload.expires_at = new Date(newCredential.value.expiresAt).toISOString();
    }
    await axios.post("/api/user/cli-credentials", payload);
    success.value ="证书凭证已绑定到当前账号";
    newCredential.value = { name:"", publicKey:"", expiresAt:"" };
    showCredentialForm.value = false;
    await loadCredentials();
  } catch (err) {
    error.value = err.response?.data?.detail || err.message ||"绑定证书凭证失败";
  } finally {
    creatingCredential.value = false;
  }
}

async function toggleCredential(credentialId) {
  try {
    await axios.put(`/api/user/cli-credentials/${credentialId}/toggle`);
    await loadCredentials();
  } catch (err) {
    error.value = err.response?.data?.detail || err.message ||"更新证书凭证失败";
  }
}

async function removeCredential(credentialId) {
  if (!(await showConfirm({ message:"确定删除该证书凭证吗？", danger: true }))) return;
  try {
    await axios.delete(`/api/user/cli-credentials/${credentialId}`);
    await loadCredentials();
  } catch (err) {
    error.value = err.response?.data?.detail || err.message ||"删除证书凭证失败";
  }
}
</script>
