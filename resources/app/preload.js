/**
 * VERTEX AI Trader — Preload Script (IPC Context Bridge)
 *
 * Exposes a safe API to the renderer process for:
 *   - Subscription validation and Stripe checkout
 *   - BloFin onboarding flow (account creation, email verification, API key save)
 *   - Backend control (start/stop trading)
 *   - VPN toggle
 *   - Auto-updater
 *   - Window management (minimize to tray)
 *   - State persistence
 *
 * Security: The Stripe secret key is NEVER exposed to the renderer.
 * Only server-side IPC handlers can call the Stripe API.
 */

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('electronAPI', {
    // ─── Subscription ──────────────────────────────────────────────────────
    /** Validate against the hardcoded free account */
    validateFreeAccount: (email, password) => ipcRenderer.invoke('validate-free-account', email, password),
    /** Create a Stripe Checkout Session for subscription purchase */
    createCheckoutSession: (email, username) => ipcRenderer.invoke('create-checkout-session', email, username),
    /** Verify a Stripe Checkout Session after redirect */
    verifyCheckout: (sessionId) => ipcRenderer.invoke('verify-checkout', sessionId),
    /** Check current subscription status */
    checkSubscription: () => ipcRenderer.invoke('check-subscription'),

    // ─── Onboarding (BloFin) ─────────────────────────────────────────────
    /** Open the BloFin registration page in the default browser */
    openBlofinRegistration: () => ipcRenderer.invoke('open-external', 'https://www.blofin.com/register'),
    /** Save BloFin API credentials to disk */
    saveBlofinCredentials: (credentials) => ipcRenderer.invoke('save-blofin-credentials', credentials),
    /** Check onboarding status */
    getOnboardingStatus: () => ipcRenderer.invoke('get-onboarding-status'),

    // ─── Backend Control ──────────────────────────────────────────────────
    /** Start the trading engine */
    startTrading: () => ipcRenderer.invoke('start-trading'),
    /** Stop the trading engine */
    stopTrading: () => ipcRenderer.invoke('stop-trading'),
    /** Get backend status */
    getBackendStatus: () => ipcRenderer.invoke('get-backend-status'),

    // ─── VPN ──────────────────────────────────────────────────────────────
    /** Toggle the VPN client */
    toggleVpn: (enabled) => ipcRenderer.invoke('toggle-vpn', enabled),
    /** Get current VPN status */
    getVpnStatus: () => ipcRenderer.invoke('get-vpn-status'),

    // ─── Auto-updater ─────────────────────────────────────────────────────
    /** Check for updates */
    checkForUpdates: () => ipcRenderer.invoke('check-for-updates'),
    /** Install downloaded update */
    installUpdate: () => ipcRenderer.invoke('install-update'),

    // ─── Window Management ────────────────────────────────────────────────
    /** Reload the window to a specific path */
    reloadWindow: (url) => ipcRenderer.invoke('reload-window', url),
    /** Minimize the window to the system tray */
    minimizeToTray: () => ipcRenderer.invoke('minimize-to-tray'),
    /** Toggle developer tools */
    toggleDeveloperTools: () => ipcRenderer.invoke('toggle-devtools'),
    /** Open a URL in the default browser */
    openExternal: (url) => ipcRenderer.invoke('open-external', url),

    // ─── State Persistence ────────────────────────────────────────────────
    /** Get the current app state */
    getAppState: () => ipcRenderer.invoke('get-app-state'),
    /** Save app state */
    saveAppState: (state) => ipcRenderer.invoke('save-app-state', state),
    /** Get subscription status */
    getSubscriptionStatus: () => ipcRenderer.invoke('get-subscription-status'),

    // ─── Stripe (read-only checks, never exposes secret key) ─────────────
    /** Check if Stripe secret key is configured */
    getStripeKeyStatus: () => ipcRenderer.invoke('get-stripe-key'),

    // ─── Credential File Reader ──────────────────────────────────────────
    /** Read a credential file from the user's OneDrive folder */
    readCredentialFile: (relativePath) => ipcRenderer.invoke('read-credential-file', relativePath),

    // ─── Event Listeners ──────────────────────────────────────────────────
    /** Listen for subscription expiration events */
    onSubscriptionExpired: (callback) => ipcRenderer.on('subscription-expired', (_event, ...args) => callback(...args)),
    /** Listen for backend disconnection events */
    onBackendDisconnected: (callback) => ipcRenderer.on('backend-disconnected', (_event, ...args) => callback(...args)),
    /** Listen for update status events */
    onUpdateStatus: (callback) => ipcRenderer.on('update-status', (_event, ...args) => callback(...args)),
    /** Listen for Stripe checkout success redirect */
    onCheckoutSuccess: (callback) => ipcRenderer.on('checkout-success', (_event, ...args) => callback(...args)),
    /** Listen for Stripe checkout cancel */
    onCheckoutCancel: (callback) => ipcRenderer.on('checkout-cancel', (_event, ...args) => callback(...args)),
    /** Listen for window state changes */
    onWindowStateChange: (callback) => ipcRenderer.on('window-state-change', (_event, ...args) => callback(...args)),
    /** Listen for toggle voice requests from tray */
    onToggleVoice: (callback) => ipcRenderer.on('toggle-voice', (_event, ...args) => callback(...args)),
    /** Listen for toggle trading requests from tray */
    onToggleTrading: (callback) => ipcRenderer.on('toggle-trading', (_event, ...args) => callback(...args)),
});
