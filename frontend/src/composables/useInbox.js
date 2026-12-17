import { ref, watch, onMounted, onBeforeUnmount } from "vue";
import axios from "axios";
import { toastError } from "@/utils/notify";

export function useInbox(team, opened) {
  const messages = ref([]);
  const unread = ref(0);
  const messagesLoading = ref(false);
  const messagesError = ref("");
  let timer;
  let request = 0;

  async function refreshMessages() {
    const teamId = team();
    if (!teamId) return;
    const ticket = ++request;
    const full = opened();
    messagesLoading.value = full && !messages.value.length;
    try {
      const { data } = await axios.get("/api/messages", {
        params: { team_id: teamId, count_only: !full },
      });
      if (ticket !== request) return;
      messagesError.value = "";
      unread.value = data.unread;
      if (full) messages.value = data.items;
    } catch {
      if (ticket === request && full) messagesError.value = "消息加载失败，请刷新重试";
    } finally {
      if (ticket === request) messagesLoading.value = false;
    }
  }

  async function readMessages(ids) {
    const teamId = team();
    if (!teamId || !ids.length) return;
    try {
      await axios.post("/api/messages/read", { ids }, { params: { team_id: teamId } });
      if (team() === teamId) await refreshMessages();
    } catch {
      if (team() === teamId) toastError("标记已读失败，请稍后重试");
    }
  }

  watch([team, opened], () => {
    request++;
    messages.value = [];
    messagesError.value = "";
    messagesLoading.value = false;
    if (!team()) unread.value = 0;
    refreshMessages();
  }, { immediate: true });
  watch(team, () => { unread.value = 0; }, { flush: "sync" });

  function updateVisible() {
    if (!document.hidden) refreshMessages();
  }
  onMounted(() => {
    timer = setInterval(updateVisible, 30000);
    document.addEventListener("visibilitychange", updateVisible);
    window.addEventListener("taskFinished", updateVisible);
    window.addEventListener("approvalChanged", updateVisible);
  });
  onBeforeUnmount(() => {
    request++;
    clearInterval(timer);
    document.removeEventListener("visibilitychange", updateVisible);
    window.removeEventListener("taskFinished", updateVisible);
    window.removeEventListener("approvalChanged", updateVisible);
  });

  return { messages, messagesLoading, messagesError, unread, refreshMessages, readMessages };
}
