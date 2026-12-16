<template>
  <div class="unified-host-manager">
    <!-- 直接显示AgentHostManager，它内部有标签页和筛选器 -->
    <AgentHostManager ref="agentHostManager" />
  </div>
</template>

<script>
import axios from "axios";
import { computed, onMounted, ref, watch } from "vue";
import AgentHostManager from "./AgentHostManager.vue";
import HostManager from "./HostManager.vue";

export default {
  name:"UnifiedHostManager",
  components: {
    HostManager,
    AgentHostManager,
  },
  setup() {
    const filterType = ref("all");
    const sshHosts = ref([]);
    const agentHosts = ref([]);
    const allHostsLoading = ref(false);
    const hostManagerRef = ref(null);
    const agentHostManagerRef = ref(null);

    const allHosts = computed(() => {
      if (filterType.value !== 'all') return [];
      // 合并SSH和Agent主机，SSH主机标记为host_type: 'ssh'
      const ssh = (sshHosts.value || []).map(h => ({ ...h, host_type: 'ssh' }));
      const agent = (agentHosts.value || []).map(h => ({ ...h, host_type: h.host_type || 'agent' }));
      return [...ssh, ...agent];
    });

    const loadAllHosts = async () => {
      if (filterType.value !== 'all') return;
      allHostsLoading.value = true;
      try {
        const [sshRes, agentRes] = await Promise.all([
          axios.get('/api/hosts'),
          axios.get('/api/agent-hosts')
        ]);
        sshHosts.value = sshRes.data?.hosts || [];
        agentHosts.value = agentRes.data?.hosts || [];
      } catch (error) {
        console.error('加载主机列表失败:', error);
      } finally {
        allHostsLoading.value = false;
      }
    };

    // Agent主机状态相关方法
    const getAgentStatusBadgeClass = (status) => {
      const statusMap = {
        'online': 'bg-green-600 text-white',
        'offline': 'bg-slate-500 text-white',
        'connecting': 'bg-amber-400 text-foreground'
      };
      return statusMap[status] || 'bg-slate-500 text-white';
    };

    const getAgentStatusIcon = (status) => {
      const iconMap = {
        'online': 'circle',
        'offline': 'circle',
        'connecting': 'spinner  animate-spin'
      };
      return iconMap[status] || 'circle';
    };

    const getAgentStatusText = (status) => {
      const textMap = {
        'online': '在线',
        'offline': '离线',
        'connecting': '连接中'
      };
      return textMap[status] || '未知';
    };

    watch(filterType, (newVal) => {
      if (newVal === 'all') {
        loadAllHosts();
      }
    });

    onMounted(() => {
      if (filterType.value === 'all') {
        loadAllHosts();
      }
    });

    return {
      filterType,
      allHosts,
      allHostsLoading,
      loadAllHosts,
      hostManagerRef,
      agentHostManagerRef,
      getAgentStatusBadgeClass,
      getAgentStatusIcon,
      getAgentStatusText,
    };
  },
  methods: {
    showSshAddModal() {
      const hostManager = this.$refs.hostManager || this.$refs.hostManagerHidden;
      if (hostManager) {
        hostManager.showAddModal = true;
      }
    },
    openAgentAddModal(type) {
      const agentHostManager = this.$refs.agentHostManager || this.$refs.agentHostManagerHidden;
      if (agentHostManager) {
        agentHostManager.openAddModal(type);
      }
    },
    handleSshHostAction(action, host) {
      const hostManager = this.$refs.hostManager || this.$refs.hostManagerHidden;
      if (hostManager) {
        if (action === 'test') {
          hostManager.testConnection(host);
        } else if (action === 'edit') {
          hostManager.editHost(host);
        } else if (action === 'delete') {
          hostManager.deleteHost(host);
        }
      }
    },
    handleAgentHostAction(action, host) {
      const agentHostManager = this.$refs.agentHostManager || this.$refs.agentHostManagerHidden;
      if (agentHostManager) {
        if (action === 'view') {
          agentHostManager.viewHost(host);
        } else if (action === 'edit') {
          agentHostManager.editHost(host);
        } else if (action === 'delete') {
          agentHostManager.deleteHost(host);
        }
      }
    }
  }
};
</script>

<style scoped>
.unified-host-manager {
  padding: 0;
  min-height: 100%;
}
</style>
