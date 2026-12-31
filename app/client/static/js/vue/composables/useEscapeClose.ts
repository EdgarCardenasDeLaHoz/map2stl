import { onBeforeUnmount, watch, type Ref } from 'vue';
import { pushEscape } from '../../modules/ui/escape-stack.js';

/**
 * Close a dialog or popup menu with Escape while `open` is true. The most recently opened one
 * closes first (modules/ui/escape-stack.js). `menu: true` for a popup menu, which also closes
 * when a dialog opens.
 */
export function useEscapeClose(open: Ref<boolean>, close: () => void, opts: { menu?: boolean } = {}) {
    let off: (() => void) | null = null;
    const stop = () => { off?.(); off = null; };
    watch(open, (v) => {
        stop();
        if (v) off = pushEscape(close, opts);
    }, { immediate: true });
    onBeforeUnmount(stop);
}
