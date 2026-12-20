import { defineStore } from 'pinia';
import { ref } from 'vue';

import { LiveSocket, type LiveState } from '../api/ws';
import { useInbox } from './inbox';
import { useSession } from './session';
import { useSnapshot } from './snapshot';

/** The live socket while the app is in front; the stores take the events. */
export const useLive = defineStore('live', () => {
  const state = ref<LiveState>('offline');
  let socket: LiveSocket | null = null;

  function start() {
    const inbox = useInbox();
    const snapshot = useSnapshot();
    const session = useSession();
    socket ??= new LiveSocket({
      onEvent: (event) => {
        if (event.topic.startsWith('notify.')) inbox.applyEvent(event.topic, event.data);
        else snapshot.applyEvent(event.topic, event.data);
      },
      onResync: () => {
        void inbox.load();
        void snapshot.load();
      },
      onState: (next) => (state.value = next),
      onRefused: () => {
        // A refused handshake is either the network or a revoked token: ask the API.
        void inbox.load().then(() => {
          if (session.revoked) stop();
        });
      },
    });
    socket.start();
  }

  function stop() {
    socket?.stop();
  }

  return { state, start, stop };
});
