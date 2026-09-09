const { app, BrowserWindow, Tray, Menu, ipcMain, dialog, shell, nativeImage, screen } = require('electron');
const { autoUpdater } = require('electron-updater');
const path = require('path');
const http = require('http');
const fs = require('fs');

const PROJECT_ROOT = path.resolve(__dirname);
const DASHBOARD_DIR = path.join(PROJECT_ROOT, 'dashboard');
const TEMPLATE_DIR = path.join(DASHBOARD_DIR, 'templates');
const STATIC_DIR = path.join(DASHBOARD_DIR, 'static');
const LANDING_DIR = path.join(PROJECT_ROOT, 'src', 'landing');
const ONBOARDING_DIR = path.join(PROJECT_ROOT, 'src', 'onboarding');

const EMBEDDED_HOST = '127.0.0.1';
const EMBEDDED_PORT = 32100;
const EMBEDDED_URL = 'http://' + EMBEDDED_HOST + ':' + EMBEDDED_PORT;

let mainWindow = null;
let embeddedServer = null;

const MIME_TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.json': 'application/json',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.ico': 'image/x-icon',
    '.woff': 'font/woff',
    '.woff2': 'font/woff2',
    '.ttf': 'font/ttf',
    '.txt': 'text/plain; charset=utf-8',
};

function serveFile(filePath, res) {
    fs.readFile(filePath, (err, data) => {
        if (err) {
            res.writeHead(404, { 'Content-Type': 'text/plain' });
            res.end('Not found');
            return;
        }
        const ext = path.extname(filePath).toLowerCase();
        const contentType = MIME_TYPES[ext] || 'application/octet-stream';
        res.writeHead(200, { 'Content-Type': contentType });
        res.end(data);
    });
}

function createEmbeddedServer() {
    const server = http.createServer((req, res) => {
        const urlPath = req.url.split('?')[0];
        
        if (urlPath.startsWith('/static/')) {
            const subPath = urlPath.replace(/^\/static\//, '');
            const filePath = path.join(STATIC_DIR, subPath);
            if (fs.existsSync(filePath)) {
                serveFile(filePath, res);
            } else {
                serveFile(path.join(TEMPLATE_DIR, 'dashboard.html'), res);
            }
        } else if (urlPath === '/' || urlPath === '/dashboard') {
            serveFile(path.join(TEMPLATE_DIR, 'dashboard.html'), res);
        } else {
            serveFile(path.join(LANDING_DIR, 'index.html'), res);
        }
    });
    
    server.listen(EMBEDDED_PORT, EMBEDDED_HOST, () => {
        console.log('[ELECTRON] Embedded server running at ' + EMBEDDED_URL);
    });
    
    embeddedServer = server;
}

let appState = { isMaximized: false, windowBounds: { x: 100, y: 100, width: 1280, height: 800 } };
try {
    const statePath = path.join(PROJECT_ROOT, 'app-state.json');
    if (fs.existsSync(statePath)) {
        appState = JSON.parse(fs.readFileSync(statePath, 'utf-8'));
    }
} catch(e) {}

// Auto-updater configuration
if (app.isPackaged) {
    autoUpdater.autoDownload = false;
    autoUpdater.autoInstallOnAppQuit = true;
}

ipcMain.handle('check-for-updates', async () => {
    try {
        if (app.isPackaged) {
            await autoUpdater.checkForUpdates();
            return { success: true, message: 'Update found!' };
        }
        return { success: true, message: 'Development mode - no auto-update' };
    } catch (e) {
        return { success: false, message: e.message };
    }
});

ipcMain.handle('install-update', () => {
    try {
        if (app.isPackaged) {
            autoUpdater.quitAndInstall();
        }
        return { success: true };
    } catch (e) {
        return { success: false, message: e.message };
    }
});

function createWindow(loadPath = '/') {
    if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.show();
        return;
    }
    
    const bounds = appState.windowBounds || { x: 100, y: 100, width: 1280, height: 800 };
    
    const windowOptions = {
        x: bounds.x,
        y: bounds.y,
        width: bounds.width,
        height: bounds.height,
        minWidth: 1000,
        minHeight: 700,
        webPreferences: {
            nodeIntegration: false,
            contextIsolation: true,
            sandbox: true,
            preload: path.join(PROJECT_ROOT, 'preload.js'),
        },
        autoHideMenuBar: true,
        title: 'VERTEX AI Trader',
    };
    
    const iconCandidates = [
        path.join(__dirname, 'icons', 'vertex-icon.png'),
        path.join(PROJECT_ROOT, 'icons', 'vertex-icon.png'),
    ];
    for (const iconPath of iconCandidates) {
        if (fs.existsSync(iconPath)) {
            try {
                const trayIcon = nativeImage.createFromPath(iconPath);
                if (trayIcon && !trayIcon.isEmpty()) {
                    windowOptions.icon = trayIcon;
                    break;
                }
            } catch(e) {}
        }
    }
    
    mainWindow = new BrowserWindow(windowOptions);
    
    if (appState.isMaximized) {
        mainWindow.maximize();
    }
    
    const fullPath = loadPath.startsWith('http') ? loadPath : EMBEDDED_URL + loadPath;
    mainWindow.loadURL(fullPath).catch(err => {
        console.error('[ELECTRON] Failed to load URL:', err.message);
    });
    
    mainWindow.on('close', (event) => {
        if (!app.isQuitting) {
            event.preventDefault();
            mainWindow.hide();
        }
    });
    
    // System tray
    const trayIconPath = path.join(__dirname, 'icons', 'tray-icon.png');
    let tray = null;
    if (fs.existsSync(trayIconPath)) {
        const trayImage = nativeImage.createFromPath(trayIconPath);
        if (trayImage && !trayImage.isEmpty()) {
            const trayMenu = Menu.buildFromTemplate([
                { label: 'Show Window', click: () => mainWindow.show() },
                { type: 'separator' },
                { label: 'Quit', click: () => { app.isQuitting = true; app.quit(); } }
            ]);
            tray = new Tray(trayImage);
            tray.setToolTip('Vertex AI Trader');
            tray.setContextMenu(trayMenu);
            tray.on('click', () => {
                mainWindow.show();
            });
        }
    }
}

app.whenReady().then(async () => {
    const gotTheLock = app.requestSingleInstanceLock();
    if (!gotTheLock) {
        app.quit();
        return;
    }
    
    createEmbeddedServer();
    createWindow('/');
});

app.on('window-all-closed', () => {
    if (!app.isQuitting) {
        // Keep in tray
    } else {
        app.quit();
    }
});
