using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using BepInEx;
using BepInEx.Logging;
using Dungeonator;
using EtgGym.Arena;
using EtgGym.Net;
using HarmonyLib;
using UnityEngine;

namespace EtgGym
{
    [BepInPlugin(Guid, Name, Version)]
    public class EtgGymPlugin : BaseUnityPlugin
    {
        public const string Guid = "com.etggym.demo";
        public const string Name = "EtgGym";
        public const string Version = "0.1.0";

        internal static ManualLogSource LogSource;

        // S2.5-P0 runtime training mode (ADR-029). Public static so TCP/telemetry can read it.
        internal static volatile bool TrainingEnabled;
        private readonly RollEvidence _rollEvidence = new RollEvidence();
        private GameManager _idlePauseOwner;
        private long _lastFrameTicks;
        private long _lastResourceTicks;
        private double _maxFrameMs;
        private bool _lastFocused;

        private static readonly HashSet<Projectile> TrackedProjectiles = new HashSet<Projectile>();
        private static int ProjectilesAdded;
        private static int ProjectilesRemoved;

        private bool _verbose;
        private float _sinceStatus;

        // E1 movement test
        private bool _moveTest;
        private float _moveTestEnd;
        private float _moveTestStart;
        private Vector2 _moveTestStartPos;

        // E1 fire test
        private bool _fireTest;
        private float _fireStartAt;
        private float _fireTestEnd;
        private float _fireDownEnd;
        private bool _fireStarted;
        private bool _fireUpPending;
        private float _fireUpEnd;

        // E2 aim test
        private bool _aimTest;
        private float _aimTestEnd;

        // S1-A arena setup
        private bool _pendingArenaSetup;
        private int _pendingArenaPhase;
        private float _pendingArenaDeadline;
        private float _arenaCheckAt;
        private bool _consistencyRunning;
        private bool _softResetRunning;

        // S1-C TCP
        private TcpServer _tcp;
        private int _obsSeq;
        private TcpAction _lastAction;
        private bool _hasLastAction;
        private bool _prevShoot;
        private bool _prevRoll;
        private float _forceFireDownUntil;
        private float _forceFireUpUntil;
        private bool _tcpWasConnected;
        // S3-A (ADR-034): fixed 15 Hz decisions on SCALED game time. Actions are
        // applied every frame; only observation publication follows this clock.
        private const float DecisionInterval = 1f / 15f;
        private float _nextDecisionTime;
        // ADR-138: last applied action seq already published; suppresses stale
        // duplicate observations when the next action has not been applied yet.
        private int _lastPublishedActionSeq = int.MinValue;
        private float _configuredTimescale = 1f;
        // ADR-136: startup default for the optional red shotgun roster; TCP reset
        // can override per episode via action.red_shotgun and disconnect restores it.
        private bool _configuredRedShotgun;
        private int _lastResetSeq = -1;
        private int _tcpResetAckSeq = -1;
        private bool _tcpResetOk;
        private bool _attackProbe;
        // ADR-221: adds wall_boxes and pits to the room observation after a reset that asked for terrain_probe.
        private bool _terrainProbe;

        // ADR-065: C#-side human teleop (TCP action.human=1). Default off; when off
        // every training/eval path is unchanged. When on, TickTcp skips
        // ApplyTcpAction (no forced input), samples real game input and emits
        // additive "human" obs fields at 15 Hz.
        private bool _humanTeleop;
        private float _humanX;
        private float _humanY;
        private bool _humanRollLatched;
        private float _lastHumanErrorLog;
        private const float HumanDeadzone = 0.20f;

        // ADR-070: hybrid DAgger takeover (action.human=1 && action.takeover=1).
        // Policy actions drive the player; any frame where the human presses a
        // move key releases forced input and lets the real input drive; release
        // restores the last TCP action. Default off = ADR-065 / training paths.
        private bool _humanTakeover;
        private bool _takeoverActive;

        // S2.5-P0 runtime TrainingMode (ADR-029)
        private bool _trainingModeInit;
        private bool _tcpWasConnectedForMode;

        // S1-C TrainingBoot
        private bool _bootRunning;
        private bool _bootDone;
        private bool _bootInvulnerable;
        private bool _bootResetGuns;
        private bool _pauseWatchdog;
        private float _lastWatchdogLog;
        private bool _keepFocus;
        private float _lastFocusTime;
        private bool _windowed;
        private int _windowWidth;
        private int _windowHeight;
        private bool _windowApplied;
        private bool _diagnostics;
        private static bool _pixelatorDiag;
        private float _lastDiag;
        private static int _renderCount;

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr FindWindow(string className, string windowName);
        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);
        [DllImport("user32.dll")]
        private static extern bool BringWindowToTop(IntPtr hWnd);
        [DllImport("user32.dll")]
        private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int maxCount);
        [DllImport("user32.dll")]
        private static extern bool IsIconic(IntPtr hWnd);
        [DllImport("user32.dll")]
        private static extern bool PostMessage(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

        private void Awake()
        {
            LogSource = Logger;
            Logger.LogInfo(Name + " " + Version + " loaded.");
            Logger.LogInfo("Keys: P toggle TrainingMode | F2 reset | K repair gun/hand/aim | L recover player state | O save rainbow mode OFF | F3 clear arena | F4 force Pilot (select screen) / setup FIXED ARENA (Foyer -> 1-1 -> 20x20 runtime room) | F5 timescale | H toggle test mode (invulnerable) | J 20x consistency test | T 20x soft reset test | F6 room/projectile info | F7 dump DB | F8 status | F9 move | F10 roll | F11 fire | F12 aim");

            // ADR-029c: focus-loss pause patch is always installed; its Prefix is a no-op
            // outside training mode. Install it on its own Harmony instance so toggling
            // HarmonyProjectiles for diagnostics cannot disable this fix.
            try
            {
                new Harmony(Guid + ".focus").PatchAll(typeof(FocusPausePatch));
                Logger.LogInfo("[MODE] focus-pause patch installed (active only in TrainingMode=ON).");
            }
            catch (Exception ex)
            {
                Logger.LogError("[MODE] focus-pause patch FAILED: " + ex);
            }

            bool harmonyProjectiles = Config.Bind("Training", "HarmonyProjectiles", true,
                "Install Projectile lifecycle Harmony patches (disable for diagnostics).").Value;
            bool deathGuard = Config.Bind("Training", "DeathGuard", false,
                "Training-only: intercept player death and soft-reset instead of returning to Breach.").Value;
            if (harmonyProjectiles || deathGuard)
            {
                try
                {
                    Harmony harmony = new Harmony(Guid);
                    if (harmonyProjectiles)
                    {
                        harmony.PatchAll(typeof(ProjectileStartPatch));
                        harmony.PatchAll(typeof(ProjectileDespawnPatch));
                        harmony.PatchAll(typeof(ProjectileDestroyPatch));
                        Logger.LogInfo("[E4] Harmony lifecycle patches installed.");
                    }
                    if (deathGuard)
                    {
                        harmony.PatchAll(typeof(PlayerDeathGuardPatch));
                        ArenaController.DeathGuardEnabled = true;
                        Logger.LogInfo("[S1-B] death guard patch installed.");
                    }
                }
                catch (Exception ex)
                {
                    Logger.LogError("[E4] Harmony patch failed: " + ex);
                }
            }
            else
            {
                Logger.LogInfo("[E4] Harmony patches disabled by config.");
            }
            if (!deathGuard)
            {
                Logger.LogInfo("[S1-B] death guard disabled by config.");
            }

            // ADR-136: optional 4th fixed-arena enemy (red BulletShotgunMan). Default off
            // keeps the three-Bullet-Kin room byte-for-byte unchanged.
            bool redShotgunEnemy = Config.Bind("Training", "RedShotgunEnemy", false,
                "ADR-136: spawn one red shotgun enemy (BulletShotgunMan) as a 4th fixed enemy; default off.").Value;
            ArenaController.RedShotgunEnabled = redShotgunEnemy;
            ArenaController.RosterMode = -1;
            _configuredRedShotgun = redShotgunEnemy;
            Logger.LogInfo("[S1-A] red shotgun enemy=" + redShotgunEnemy);

            bool enableTcp = Config.Bind("Training", "EnableTcp", true,
                "Start the local TCP server (disable for V0 diagnostics).").Value;
            if (enableTcp)
            {
                try
                {
                    _tcp = new TcpServer(TcpServer.DefaultPort);
                    _tcp.Start();
                }
                catch (Exception ex)
                {
                    Logger.LogError("[S1-C] TCP server failed to start: " + ex);
                }
            }
            else
            {
                Logger.LogInfo("[S1-C] TCP server disabled by config.");
            }

            _diagnostics = Config.Bind("Training", "Diagnostics", true,
                "Emit readiness/focus/gun/AI/projectile diagnostics every second (only while TrainingMode is on).").Value;
            _pixelatorDiag = Config.Bind("Training", "PixelatorDiagnostics", true,
                "Log Pixelator fade/saturation/color at mode, focus and watchdog events (read-only diagnosis for black-screen bug).").Value;
            Camera.onPreCull += OnPreCullDiagnostic;
            Logger.LogInfo("[DIAG] Diagnostics=" + _diagnostics + " PixelatorDiagnostics=" + _pixelatorDiag
                + " (emitted only while TrainingMode=on)");

            try
            {
                bool autoBoot = Config.Bind("Training", "AutoBoot", true,
                    "Automatically select Pilot and enter the fixed 1-1 arena on game start.").Value;
                _bootInvulnerable = Config.Bind("Training", "BootInvulnerable", false,
                    "Keep the player invulnerable during automated boot/testing (press H to toggle).").Value;
                _bootResetGuns = Config.Bind("Training", "BootResetGuns", false,
                    "Reinitialize the player's guns during boot. Can disturb hand/gun local offsets.").Value;
                _pauseWatchdog = Config.Bind("Training", "PauseWatchdog", true,
                    "Force-unpause when focus loss freezes the game. Does NOT set PreventPausing.").Value;
                // ADR-034: the watchdog/entry restore target is configurable, not a
                // hardcoded 1f. S3-A uses 1; S3-B switches this to 2 for 2x training.
                _configuredTimescale = Mathf.Clamp(Config.Bind("Training", "Timescale", 1f,
                    "Time.timeScale restored on training entry and by the pause watchdog (S3-A=1, S3-B=2).").Value, 0.1f, 4f);
                _keepFocus = Config.Bind("Training", "KeepGameFocused", true,
                    "Restore/foreground the game window periodically (unattended training).").Value;
                _windowed = Config.Bind("Training", "Windowed", true,
                    "Use a 1280x720 window for unattended training (fullscreen pauses on focus loss).").Value;
                _windowWidth = Config.Bind("Training", "WindowWidth", 1280).Value;
                _windowHeight = Config.Bind("Training", "WindowHeight", 720).Value;
                bool trainingModeOnStart = Config.Bind("Training", "TrainingModeOnStart", false,
                    "Start with training mode on (watchdog + TCP injection active). Default off for normal play.").Value;
                try { Application.runInBackground = true; } catch { }

                // S2.5-P0: training mode is a runtime state, not a static cfg (ADR-029).
                // TCP connect turns it on, disconnect turns it off, P key toggles manually.
                TrainingEnabled = trainingModeOnStart;
                _trainingModeInit = true;
                _tcpWasConnectedForMode = false;
                Logger.LogInfo("[BOOT] AutoBoot=" + autoBoot + " BootInvulnerable=" + _bootInvulnerable
                    + " BootResetGuns=" + _bootResetGuns
                    + " PauseWatchdog=" + _pauseWatchdog + " Timescale=" + _configuredTimescale
                    + " KeepGameFocused=" + _keepFocus
                    + " Windowed=" + _windowed + " runInBackground=true"
                    + " TrainingModeOnStart=" + trainingModeOnStart
                    + " TrainingMode=" + (TrainingEnabled ? "ON" : "OFF"));
                if (autoBoot) StartCoroutine(TrainingBootCR());
            }
            catch (Exception ex)
            {
                Logger.LogError("[BOOT] AutoBoot failed to start: " + ex);
            }
        }

        private void OnDestroy()
        {
            BodyProbe.End();
            DamageProbe.End();
            ProjectileCourse.End();
            _rollEvidence.Reset();
            Camera.onPreCull -= OnPreCullDiagnostic;
            if (_tcp != null) _tcp.Stop();
        }

        internal static void TrackAdd(Projectile projectile)
        {
            if (projectile == null) return;
            if (TrackedProjectiles.Add(projectile)) ProjectilesAdded++;
        }

        internal static void TrackRemove(Projectile projectile)
        {
            if (projectile == null) return;
            if (TrackedProjectiles.Remove(projectile)) ProjectilesRemoved++;
        }

        private void Update()
        {
            if (_idlePauseOwner != null && (!_idlePauseOwner.IsPaused || !InFixedRoom(_idlePauseOwner)))
                _idlePauseOwner = null;
            if (Input.GetKeyDown(KeyCode.F1))
            {
                Logger.LogInfo("[S1-A] F1 runtime character swap disabled: use the normal character-select screen and pick Pilot");
            }
            if (Input.GetKeyDown(KeyCode.F2)) ResetOverrides();
            if (Input.GetKeyDown(KeyCode.P)) SetTrainingMode(!TrainingEnabled, "P-key");
            TickTrainingModeFromTcp();
            TickPauseWatchdog();
            TickFocusKeeper();
            TickDiagnostics();
            TickArenaResources();

            if (Input.GetKeyDown(KeyCode.F8))
            {
                _verbose = !_verbose;
                Logger.LogInfo("EtgGym status log: " + (_verbose ? "ON" : "OFF"));
                if (_verbose) LogStatus("manual");
            }

            if (Input.GetKeyDown(KeyCode.H)) ArenaController.ToggleTestMode();
            if (Input.GetKeyDown(KeyCode.J)) StartConsistencyTest();
            if (Input.GetKeyDown(KeyCode.T)) StartSoftResetTest();
            if (Input.GetKeyDown(KeyCode.K)) ArenaController.RepairPlayer(FindAnyPlayer());
            if (Input.GetKeyDown(KeyCode.L)) RecoverPlayerState();
            if (Input.GetKeyDown(KeyCode.O)) SaveRainbowOff();
            if (Input.GetKeyDown(KeyCode.F7)) DumpBulletKinEntries();
            if (Input.GetKeyDown(KeyCode.F4)) StartArenaSetup(FindAnyPlayer());

            PlayerController player = FindAnyPlayer();
            if (player == null)
            {
                BodyProbe.End();
                DamageProbe.End();
                if (_verbose) LogStatus("no-player");
                return;
            }

            // Keep a pending death guarded until resume. Setup would force-unpause.
            if (!GamePaused() && ArenaController.ConsumeDeathReset())
            {
                BodyProbe.End();
                DamageProbe.Fail("death_reset");
                Logger.LogWarning("[S1-B] death guard: executing queued soft reset");
                bool resetOk = ArenaController.IsInDungeon() && ArenaController.SoftReset(player);
                Logger.LogInfo("[S1-B] death guard reset ok=" + resetOk);
                if (!resetOk && player.healthHaver != null)
                {
                    player.healthHaver.PreventAllDamage = false;
                    player.healthHaver.ForceSetCurrentHealth(player.healthHaver.GetMaxHealth());
                }
            }

            if (Input.GetKeyDown(KeyCode.F3))
            {
                ArenaController.ClearSpawned(player);
                _arenaCheckAt = Time.unscaledTime + 1f;
            }
            if (Input.GetKeyDown(KeyCode.F5)) ToggleTimescale();
            if (Input.GetKeyDown(KeyCode.F6))
            {
                if (Input.GetKey(KeyCode.LeftShift) || Input.GetKey(KeyCode.RightShift))
                {
                    ArenaController.ToggleTestMode();
                }
                else
                {
                    LogProjectileCounts(player);
                    ArenaController.LogRoomInfo("F6");
                    ArenaController.LogCounts(player, "F6");
                }
            }
            if (Input.GetKeyDown(KeyCode.F9)) StartMoveTest(player);
            if (Input.GetKeyDown(KeyCode.F10)) TestDodgeRoll(player);
            if (Input.GetKeyDown(KeyCode.F11)) StartFireTest(player);
            if (Input.GetKeyDown(KeyCode.F12)) StartAimTest(player);

            TickMoveTest(player);
            TickFireTest(player);
            TickAimTest(player);
            TickArenaSetup(player);
            TickArenaCheck(player);
            TickTcp(player);

            if (_verbose)
            {
                _sinceStatus += Time.unscaledDeltaTime;
                if (_sinceStatus >= 0.5f)
                {
                    _sinceStatus = 0f;
                    LogStatus("tick");
                }
            }
        }

        private static PlayerController GetPlayer()
        {
            GameManager gm = GameManager.Instance;
            if (gm == null) return null;
            return gm.PrimaryPlayer;
        }

        private static PlayerController FindAnyPlayer()
        {
            PlayerController player = GetPlayer();
            if (player != null) return player;

            PlayerController[] all = UnityEngine.Object.FindObjectsOfType<PlayerController>();
            for (int i = 0; i < all.Length; i++)
            {
                if (all[i] != null && all[i].gameObject != null && all[i].gameObject.activeInHierarchy)
                {
                    return all[i];
                }
            }
            return null;
        }

        private void SaveRainbowOff()
        {
            try
            {
                GameStatsManager gsm = GameStatsManager.Instance;
                if (gsm == null)
                {
                    Logger.LogInfo("[S1] rainbow save failed: GameStatsManager null");
                    return;
                }

                bool before = gsm.rainbowRunToggled;
                gsm.rainbowRunToggled = false;
                bool ok = GameStatsManager.Save();
                Logger.LogInfo("[S1] rainbowRunToggled " + before + " -> " + gsm.rainbowRunToggled
                    + " IsRainbowRun=" + gsm.IsRainbowRun
                    + "; GameStatsManager.Save()=" + ok);
            }
            catch (Exception ex)
            {
                Logger.LogError("[S1] rainbow save failed: " + ex);
            }
        }

        private void RecoverPlayerState()
        {
            GameManager gm = GameManager.Instance;
            if (gm != null)
            {
                gm.IsSelectingCharacter = false;
                GameManager.IsReturningToBreach = false;
            }

            PlayerController player = FindAnyPlayer();
            if (player != null)
            {
                ArenaController.RepairPlayer(player);
            }
            Logger.LogInfo("[S1-A] recover: player=" + (player != null ? player.characterIdentity.ToString() : "null"));
        }

        private void ResetOverrides()
        {
            _moveTest = false;
            _fireTest = false;
            _aimTest = false;
            _fireUpPending = false;
            _pendingArenaSetup = false;
            _arenaCheckAt = 0f;
            Time.timeScale = 1f;

            PlayerController player = GetPlayer();
            if (GameManager.Instance != null) GameManager.Instance.PreventPausing = false;
            if (player != null)
            {
                ArenaController.ClearSpawned(player);
                player.usingForcedInput = false;
                player.forcedInput = Vector2.zero;
                player.forceFire = false;
                player.forceFireDown = false;
                player.forceFireUp = false;
                player.forceAimPoint = null;
            }
            Logger.LogInfo("[reset] all overrides cleared, timescale=1");
        }

        // S2.5-P0 runtime training mode switch (ADR-029).
        private void SetTrainingMode(bool enabled, string reason)
        {
            if (TrainingEnabled == enabled) return;
            LogPixelator("mode-before:" + reason);
            TrainingEnabled = enabled;
            Logger.LogInfo("[MODE] TrainingMode=" + (enabled ? "ON" : "OFF") + " reason=" + reason
                + " (watchdog=" + (enabled && _pauseWatchdog ? "active" : "idle") + ")");
            LogPixelator("mode-after:" + reason);
            if (enabled) RestoreTrainingRenderState(reason);
            else
            {
                _rollEvidence.Reset();
                BodyProbe.End();
                DamageProbe.End();
                ProjectileCourse.End(reason == "tcp-disconnect");
                ResetHumanTeleop("training-off");
                ArenaController.RedShotgunEnabled = _configuredRedShotgun;
                ArenaController.RosterMode = -1;
                ClearTrainingTimescale();
                if (reason == "tcp-disconnect") PauseIdleArena();
            }
        }

        private static bool GamePaused()
        {
            return GameManager.HasInstance && GameManager.Instance.IsPaused;
        }

        private static bool InFixedRoom(GameManager gm)
        {
            return gm != null && !gm.IsLoadingLevel && !gm.IsFoyer
                && ArenaController.IsFixedArenaReady && ArenaController.IsPilot(gm.PrimaryPlayer)
                && gm.PrimaryPlayer.CurrentRoom == ArenaController.FixedArenaRoom;
        }

        private void PauseIdleArena()
        {
            GameManager gm = GameManager.HasInstance ? GameManager.Instance : null;
            if (!InFixedRoom(gm) || gm.IsPaused) return;
            gm.Pause();
            if (gm.IsPaused) _idlePauseOwner = gm;
            Logger.LogInfo("[idle] tcp-disconnect paused=" + gm.IsPaused + " frame=" + Time.frameCount);
        }

        // ADR-065: leave human teleop mode and clear its per-session state.
        private void ResetHumanTeleop(string reason)
        {
            if (!_humanTeleop) return;
            _humanTeleop = false;
            _humanTakeover = false;
            _takeoverActive = false;
            _humanRollLatched = false;
            _humanX = 0f;
            _humanY = 0f;
            Logger.LogInfo("[MODE] HumanTeleop=OFF reason=" + reason);
        }

        // ADR-065: human teleop always plays at 1x real time; training keeps cfg.
        private float ActiveTimescaleTarget
        {
            get { return _humanTeleop ? 1f : _configuredTimescale; }
        }

        // ADR-036: BraveTime recomputes Time.timeScale from its multiplier list, so a
        // one-off assignment gets overwritten back to 1 during steady-state play.
        // Keep the configured S3-B timescale as a persistent multiplier owned by this
        // plugin GameObject; clear it when training stops so normal play is untouched.
        private void ApplyTrainingTimescale()
        {
            float target = ActiveTimescaleTarget;
            BraveTime.ClearAllMultipliers();
            if (target > 1.001f)
            {
                BraveTime.RegisterTimeScaleMultiplier(target, gameObject);
            }
            Time.timeScale = target;
        }

        private void ClearTrainingTimescale()
        {
            try
            {
                BraveTime.ClearMultiplier(gameObject);
            }
            catch (Exception ex)
            {
                LogSource.LogWarning("[BOOT] clear training timescale multiplier failed: " + ex.Message);
            }
            if (!GamePaused()) Time.timeScale = 1f;
        }

        // ADR-031: one-time sanitization at the OFF->ON training boundary. The game can
        // still sit in the pre-training pause fade (fade=0/sat=0/ts=0). A later
        // ForceUnpause (death guard / soft reset) restores saturation but NOT fade,
        // leaving the world black while UI keeps rendering. Fix it once at entry;
        // never touch Pixelator again while training runs, so manual Esc stays intact
        // (ADR-029b) and room fades are not clobbered.
        private void RestoreTrainingRenderState(string reason)
        {
            LogPixelator("entry-before:" + reason);
            try
            {
                GameManager gm = GameManager.Instance;
                if (gm != null && gm.IsPaused)
                {
                    if (_idlePauseOwner != gm || !InFixedRoom(gm))
                    {
                        LogSource.LogInfo("[idle] preserving existing pause");
                        return;
                    }
                    gm.ForceUnpause();
                    _idlePauseOwner = null;
                    LogSource.LogInfo("[idle] resumed on " + reason);
                }
                // ADR-034/036: restore the CONFIGURED steady-state timescale and keep
                // it alive via a persistent BraveTime multiplier (S3-B runs at 2x).
                ApplyTrainingTimescale();

                if (Pixelator.HasInstance && Pixelator.Instance != null)
                {
                    Pixelator px = Pixelator.Instance;
                    px.fade = 1f;
                    px.saturation = 1f;
                    px.overrideTileScale = 1;
                }
                GameManager.Options.OverrideMotionEnhancementModeForPause = false;
            }
            catch (Exception ex)
            {
                LogSource.LogWarning("[BOOT] training entry render restore failed: " + ex.Message);
            }
            LogPixelator("entry-after:" + reason);
        }

        // TCP connect -> training on; disconnect -> training off. Connections are watched
        // every frame; the server itself stays listening (lightweight, no focus steal).
        private void TickTrainingModeFromTcp()
        {
            if (!_trainingModeInit || _tcp == null) return;
            bool connected = _tcp.HasClient;
            if (connected == _tcpWasConnectedForMode) return;
            _tcpWasConnectedForMode = connected;
            SetTrainingMode(connected, connected ? "tcp-connect" : "tcp-disconnect");
        }

        private void TickPauseWatchdog()
        {
            // Only runs while training mode is on. Normal play is never touched, so the
            // player's manual Esc pause works and the plugin stays invisible.
            if (!TrainingEnabled || !_pauseWatchdog) return;
            GameManager gm = GameManager.Instance;
            if (gm == null || gm.IsLoadingLevel) return;

            // ADR-029b: a real pause (manual Esc / pause menu) is the player's intent,
            // never a fault to repair. Bailing out here keeps manual pause working even
            // while training mode is on — the old condition `gm.IsPaused || ts<=0.001`
            // used to ForceUnpause the player's own Esc, which is the exact bug the
            // user reported. Damage/death time freezes are always paused=False in the
            // logs (879 vs 1 in the 30min run), so this check loses no real coverage.
            if (gm.IsPaused) return;

            // ADR-029 handled the 0f freeze; ADR-036 also covers the 2x->1x drift
            // seen in the first S3-B run (69/77 tick samples were ts=1.00). Any
            // deviation from the active target (1x in human teleop, cfg otherwise)
            // is a fault here.
            float timescaleTarget = ActiveTimescaleTarget;
            if (Mathf.Abs(Time.timeScale - timescaleTarget) <= 0.01f) return;

            bool log = Time.realtimeSinceStartup - _lastWatchdogLog > 2f;
            string kind = Time.timeScale <= 0.001f ? "unfreeze" : "restore";
            if (log)
            {
                _lastWatchdogLog = Time.realtimeSinceStartup;
                Logger.LogInfo("[BOOT] watchdog " + kind + " paused=False"
                    + " timescale=" + Time.timeScale.ToString("F2")
                    + " -> ApplyTrainingTimescale, target=" + timescaleTarget.ToString("F2"));
                LogPixelator("watchdog-before");
            }
            ApplyTrainingTimescale();
            if (log) LogPixelator("watchdog-after");
        }

        private void ApplyTrainingWindow()
        {
            if (!_windowed || _windowApplied) return;
            try
            {
                Screen.fullScreen = false;
                Screen.SetResolution(_windowWidth, _windowHeight, false);
                _windowApplied = true;
                Logger.LogInfo("[BOOT] windowed mode applied: " + _windowWidth + "x" + _windowHeight);
            }
            catch (Exception ex)
            {
                Logger.LogError("[BOOT] windowed mode failed: " + ex.Message);
            }
        }

        private void TickFocusKeeper()
        {
            if (!_keepFocus) return;
            if (_humanTeleop) return; // ADR-065: never steal focus from a human player
            if (Time.realtimeSinceStartup - _lastFocusTime < 2f) return;
            _lastFocusTime = Time.realtimeSinceStartup;

            IntPtr hwnd = FindWindow(null, "Enter the Gungeon");
            if (hwnd == IntPtr.Zero) return;
            ShowWindow(hwnd, 9);
            BringWindowToTop(hwnd);
            SetForegroundWindow(hwnd);
        }

        private void OnPreCullDiagnostic(Camera cam)
        {
            _renderCount++;
        }

        private static string GetForegroundTitle()
        {
            IntPtr hwnd = GetForegroundWindow();
            StringBuilder sb = new StringBuilder(256);
            GetWindowText(hwnd, sb, 256);
            return sb.ToString();
        }

        // Stopwatch includes focus stalls even when Unity clamps deltaTime or is paused.
        private void TickArenaResources()
        {
            if (!_diagnostics || !ArenaController.IsFixedArenaReady || !GameManager.HasInstance
                || !InFixedRoom(GameManager.Instance))
            {
                _lastFrameTicks = 0;
                _maxFrameMs = 0;
                return;
            }
            long now = System.Diagnostics.Stopwatch.GetTimestamp();
            long hz = System.Diagnostics.Stopwatch.Frequency;
            bool focused = Application.isFocused;
            bool first = _lastFrameTicks == 0;
            double gap = first ? 0 : 1000.0 * (now - _lastFrameTicks) / hz;
            _lastFrameTicks = now;
            _maxFrameMs = Math.Max(_maxFrameMs, gap);
            if (!first && focused == _lastFocused && now - _lastResourceTicks < 5 * hz) return;
            _lastFocused = focused;
            _lastResourceTicks = now;
            Logger.LogInfo(string.Format(CultureInfo.InvariantCulture,
                "[arena-perf] utc={0:O} frame={1} render={2} game={3:F4} max_ms={4:F2} focus={5}"
                + " train={6} paused={7} owned={8} scale={9:F2} heap={10} gc={11} resets={12}"
                + " deaths={13} enemies={14} bullets={15} tracked={16}",
                DateTime.UtcNow, Time.frameCount, _renderCount, Time.time, _maxFrameMs, focused,
                TrainingEnabled, GamePaused(), _idlePauseOwner != null, Time.timeScale,
                GC.GetTotalMemory(false), GC.CollectionCount(0), ArenaController.SoftResetCount,
                ArenaController.DeathCount, StaticReferenceManager.AllEnemies.Count,
                StaticReferenceManager.AllProjectiles.Count, TrackedProjectiles.Count));
            _maxFrameMs = 0;
        }

        private void TickDiagnostics()
        {
            // Diagnostics are training-only: no log spam during normal play (ADR-029).
            if (!_diagnostics || !TrainingEnabled) return;
            if (Time.realtimeSinceStartup - _lastDiag < 1f) return;
            _lastDiag = Time.realtimeSinceStartup;

            GameManager gm = GameManager.Instance;
            PlayerController p = FindAnyPlayer();
            Logger.LogInfo(string.Format(
                "[diag] ts={0:F2} paused={1} loading={2} focus={3} fullscreen={4} screen={5}x{6} frame={7} render={8} fg={9} iconic={10}",
                Time.timeScale,
                gm != null && gm.IsPaused,
                gm != null && gm.IsLoadingLevel,
                Application.isFocused,
                Screen.fullScreen,
                Screen.width,
                Screen.height,
                Time.frameCount,
                _renderCount,
                GetForegroundTitle(),
                IsIconic(GetForegroundWindow())));

            if (p == null)
            {
                Logger.LogInfo("[diag] no player");
                return;
            }

            Gun gun = p.CurrentGun;
            tk2dBaseSprite playerSprite = p.sprite;
            tk2dBaseSprite gunSprite = gun != null ? gun.sprite : null;
            Logger.LogInfo(string.Format(
                "[diag] playerSprite={0} gunRoot={1} gunSprite={2} gunLocal={3} gunParent={4} attach={5} playerId={6} gunId={7}",
                playerSprite != null ? playerSprite.transform.position.ToString() : "null",
                gun != null ? gun.transform.position.ToString() : "null",
                gunSprite != null ? gunSprite.transform.position.ToString() : "null",
                gunSprite != null ? gunSprite.transform.localPosition.ToString() : "null",
                gunSprite != null && gunSprite.transform.parent != null ? gunSprite.transform.parent.name : "null",
                p.gunAttachPoint != null ? p.gunAttachPoint.position.ToString() : "null",
                p.GetInstanceID(),
                gun != null ? gun.GetInstanceID() : 0));

            RoomHandler room = p.CurrentRoom;
            if (room != null)
            {
                List<AIActor> enemies = room.GetActiveEnemies(RoomHandler.ActiveEnemyType.All);
                if (enemies != null)
                {
                    for (int i = 0; i < enemies.Count && i < 5; i++)
                    {
                        AIActor a = enemies[i];
                        if (a == null) continue;
                        Logger.LogInfo(string.Format(
                            "[diag] enemy={0} sealed={1} engaged={2} spec={3} shooter={4} state={5} awoken={6}",
                            a.name,
                            room.IsSealed,
                            a.HasBeenEngaged,
                            a.behaviorSpeculator != null && a.behaviorSpeculator.enabled,
                            a.aiShooter != null && a.aiShooter.enabled,
                            a.State,
                            a.HasBeenAwoken));
                    }
                }
            }

            int total = StaticReferenceManager.AllProjectiles.Count;
            int active = 0;
            var projectiles = StaticReferenceManager.AllProjectiles;
            for (int i = 0; i < projectiles.Count; i++)
            {
                Projectile pr = projectiles[i];
                if (pr != null && pr.gameObject.activeInHierarchy && pr.isActiveAndEnabled) active++;
            }
            Logger.LogInfo("[diag] projTotal=" + total + " active=" + active);

            // Read-only: capture the render state that explains "UI visible, world black".
            // fade/saturation are driven by GameManager.PixelateCR/DepixelateCR; a stuck
            // fade=0/sat=0 with paused=false is the signature we are hunting.
            LogPixelator("tick");
        }

        // Read-only diagnostics for the training-mode black screen. No state is changed.
        internal static void LogPixelator(string tag)
        {
            if (!_pixelatorDiag) return;
            try
            {
                if (!Pixelator.HasInstance || Pixelator.Instance == null)
                {
                    LogSource.LogInfo("[pix:" + tag + "] no-instance");
                    return;
                }

                Pixelator px = Pixelator.Instance;
                GameManager gm = GameManager.Instance;
                bool focusField = false;
                if (gm != null)
                {
                    try { focusField = Traverse.Create(gm).Field("m_applicationHasFocus").GetValue<bool>(); }
                    catch { }
                }

                LogSource.LogInfo(string.Format(
                    "[pix:{0}] fade={1:F3} sat={2:F3} color={3} paused={4} focusField={5} prevent={6} ts={7:F2} overridePause={8} tileScale={9}",
                    tag, px.fade, px.saturation, PixelFadeColor(),
                    gm != null && gm.IsPaused,
                    focusField,
                    gm != null && gm.PreventPausing,
                    Time.timeScale,
                    GameManager.Options.OverrideMotionEnhancementModeForPause,
                    px.overrideTileScale));
            }
            catch (Exception ex)
            {
                LogSource.LogWarning("[pix:" + tag + "] read failed: " + ex.Message);
            }
        }

        private static string PixelFadeColor()
        {
            if (!Pixelator.HasInstance || Pixelator.Instance == null) return "?";
            Traverse t = Traverse.Create(Pixelator.Instance);
            string[] names = { "FadeColor", "fadeColor", "m_fadeColor", "m_FadeColor" };
            for (int i = 0; i < names.Length; i++)
            {
                Color c;
                try
                {
                    c = t.Field(names[i]).GetValue<Color>();
                    return FmtColor(names[i], c);
                }
                catch { }
                try
                {
                    c = t.Property(names[i]).GetValue<Color>();
                    return FmtColor(names[i], c);
                }
                catch { }
            }
            return "?";
        }

        private static string FmtColor(string name, Color c)
        {
            return name + "(" + c.r.ToString("F2") + "," + c.g.ToString("F2")
                + "," + c.b.ToString("F2") + "," + c.a.ToString("F2") + ")";
        }

        private void LogStatus(string tag)
        {
            PlayerController player = FindAnyPlayer();
            if (player == null)
            {
                Logger.LogInfo("[status:" + tag + "] no player");
                return;
            }

            int aliveEnemies;
            int totalEnemies;
            CountEnemies(out aliveEnemies, out totalEnemies);

            RoomHandler room = player.CurrentRoom;
            int roomAll = room != null ? room.GetActiveEnemiesCount(RoomHandler.ActiveEnemyType.All) : -1;
            int roomClear = room != null ? room.GetActiveEnemiesCount(RoomHandler.ActiveEnemyType.RoomClear) : -1;

            Vector2 pos = player.CenterPosition;
            HealthHaver hh = player.healthHaver;
            float hp = hh != null ? hh.GetCurrentHealth() : -1f;
            float maxHp = hh != null ? hh.GetMaxHealth() : -1f;
            int activeBullets;
            int enemyBullets;
            ArenaController.CountActiveProjectiles(out activeBullets, out enemyBullets);

            Logger.LogInfo(string.Format(
                "[status:{0}] pos=({1:F2},{2:F2}) hp={3:F1}/{4:F1} floorEnemies={5}/{6} room={7}/{8} bullets={9} enemyBullets={10} harmony={11} timescale={12:F2} rolling={13} aim=({14:F2},{15:F2})",
                tag, pos.x, pos.y, hp, maxHp, aliveEnemies, totalEnemies, roomAll, roomClear,
                activeBullets, enemyBullets, TrackedProjectiles.Count, Time.timeScale,
                player.IsDodgeRolling, player.unadjustedAimPoint.x, player.unadjustedAimPoint.y));
        }

        private static void CountEnemies(out int alive, out int total)
        {
            alive = 0;
            total = 0;
            var list = StaticReferenceManager.AllEnemies;
            for (int i = 0; i < list.Count; i++)
            {
                AIActor actor = list[i];
                if (actor == null) continue;
                total++;
                if (actor.healthHaver != null && actor.healthHaver.IsAlive) alive++;
            }
        }

        private void StartMoveTest(PlayerController player)
        {
            _moveTest = true;
            _moveTestStart = Time.unscaledTime;
            _moveTestEnd = _moveTestStart + 4f;
            _moveTestStartPos = player.CenterPosition;
            Logger.LogInfo("[E1-move] start pos=" + Fmt(_moveTestStartPos));
        }

        private void TickMoveTest(PlayerController player)
        {
            if (!_moveTest) return;

            if (Time.unscaledTime >= _moveTestEnd)
            {
                player.usingForcedInput = false;
                player.forcedInput = Vector2.zero;
                _moveTest = false;
                Vector2 delta = player.CenterPosition - _moveTestStartPos;
                Logger.LogInfo("[E1-move] end pos=" + Fmt(player.CenterPosition) + " delta=" + Fmt(delta) + " moved=" + delta.magnitude.ToString("F3"));
                return;
            }

            float elapsed = Time.unscaledTime - _moveTestStart;
            Vector2 dir = (elapsed % 2f) < 1f ? Vector2.right : Vector2.left;
            player.usingForcedInput = true;
            player.forcedInput = dir;
        }

        private void TestDodgeRoll(PlayerController player)
        {
            bool ok = player.ForceStartDodgeRoll(Vector2.right);
            Logger.LogInfo("[E1-roll] ForceStartDodgeRoll(right)=" + ok + " rolling=" + player.IsDodgeRolling + " state=" + player.CurrentRollState);
        }

        private void StartFireTest(PlayerController player)
        {
            _fireTest = true;
            _fireStarted = false;
            _fireUpPending = false;
            _fireStartAt = Time.unscaledTime + 0.5f;
            _fireTestEnd = Time.unscaledTime + 4f;
            player.ChangeToGunSlot(0, true);
            Logger.LogInfo("[E1-fire] queued, switching to slot 0");
        }

        private void TickFireTest(PlayerController player)
        {
            if (_fireTest)
            {
                float now = Time.unscaledTime;
                if (!_fireStarted && now >= _fireStartAt)
                {
                    _fireStarted = true;
                    _fireDownEnd = now + 0.2f;
                    player.forceFireDown = true;
                    player.forceFire = true;
                    Logger.LogInfo("[E1-fire] start gun=" + (player.CurrentGun != null ? player.CurrentGun.name : "none") + " ammo=" + (player.CurrentGun != null ? player.CurrentGun.CurrentAmmo.ToString() : "?"));
                }

                if (_fireStarted && now >= _fireDownEnd)
                {
                    player.forceFireDown = false;
                }

                if (now >= _fireTestEnd)
                {
                    _fireTest = false;
                    player.forceFireDown = false;
                    player.forceFire = false;
                    player.forceFireUp = true;
                    _fireUpPending = true;
                    _fireUpEnd = now + 0.05f;
                    Logger.LogInfo("[E1-fire] stop firing=" + player.IsFiring + " ammo=" + (player.CurrentGun != null ? player.CurrentGun.CurrentAmmo.ToString() : "?") + " bullets=" + StaticReferenceManager.AllProjectiles.Count + " harmony=" + TrackedProjectiles.Count);
                }
            }
            else if (_fireUpPending && Time.unscaledTime >= _fireUpEnd)
            {
                player.forceFireUp = false;
                _fireUpPending = false;
            }
        }

        private void StartAimTest(PlayerController player)
        {
            _aimTest = true;
            _aimTestEnd = Time.unscaledTime + 3f;
            Logger.LogInfo("[E2-aim] start origin=" + Fmt(player.CenterPosition));
        }

        private void TickAimTest(PlayerController player)
        {
            if (!_aimTest) return;

            if (Time.unscaledTime >= _aimTestEnd)
            {
                _aimTest = false;
                player.forceAimPoint = null;
                Logger.LogInfo("[E2-aim] end unadjustedAimPoint=" + Fmt(player.unadjustedAimPoint));
                return;
            }

            Vector2 target = player.CenterPosition + new Vector2(5f, 2f);
            player.forceAimPoint = target;
            if (Time.frameCount % 30 == 0)
            {
                Logger.LogInfo("[E2-aim] target=" + Fmt(target) + " unadjustedAimPoint=" + Fmt(player.unadjustedAimPoint));
            }
        }

        private static void PostKeyDown(int vk)
        {
            IntPtr hwnd = FindWindow(null, "Enter the Gungeon");
            if (hwnd != IntPtr.Zero) PostMessage(hwnd, 0x0100, (IntPtr)vk, IntPtr.Zero);
        }

        private static void PostKeyUp(int vk)
        {
            IntPtr hwnd = FindWindow(null, "Enter the Gungeon");
            if (hwnd != IntPtr.Zero) PostMessage(hwnd, 0x0101, (IntPtr)vk, IntPtr.Zero);
        }

        private IEnumerator PressKeyCR(int vk)
        {
            PostKeyDown(vk);
            yield return new WaitForSecondsRealtime(0.09f);
            PostKeyUp(vk);
        }

        private IEnumerator SelectPilotByUiCR()
        {
            GameManager gm = GameManager.Instance;
            if (gm == null) yield break;

            gm.PreventPausing = true;
            if (gm.IsPaused) gm.ForceUnpause();
            Time.timeScale = 1f;
            string pilotPath = CharacterSelectController.GetCharacterPathFromIdentity(PlayableCharacters.Pilot);
            float deadline = Time.realtimeSinceStartup + 35f;
            int moves = 0;
            bool confirmTried = false;
            Logger.LogInfo("[BOOT] UI selection started, target=" + pilotPath);

            while (Time.realtimeSinceStartup < deadline && gm.PrimaryPlayer == null)
            {
                Foyer foyer = Foyer.Instance;
                if (foyer == null || (!gm.IsSelectingCharacter && !Foyer.IsCurrentlyPlayingCharacterSelect))
                {
                    yield return new WaitForSecondsRealtime(0.4f);
                    continue;
                }

                FoyerCharacterSelectFlag flag = foyer.CurrentSelectedCharacterFlag;
                if (flag == null)
                {
                    yield return new WaitForSecondsRealtime(0.3f);
                    continue;
                }

                if (flag.CharacterPrefabPath == pilotPath)
                {
                    if (!confirmTried)
                    {
                        Logger.LogInfo("[BOOT] UI select Pilot, pressing Space");
                        yield return StartCoroutine(PressKeyCR(0x20));
                        confirmTried = true;
                        yield return new WaitForSecondsRealtime(0.8f);
                    }
                    else
                    {
                        Logger.LogInfo("[BOOT] confirm retry, pressing Return");
                        yield return StartCoroutine(PressKeyCR(0x0D));
                        yield return new WaitForSecondsRealtime(0.8f);
                    }
                }
                else
                {
                    // Cycle right; after 8 moves try left in case the list is ordered differently.
                    int key = moves < 8 ? 0x27 : 0x25;
                    yield return StartCoroutine(PressKeyCR(key));
                    moves++;
                    yield return new WaitForSecondsRealtime(0.3f);
                }
            }

            gm.PreventPausing = false;
            Logger.LogInfo("[BOOT] UI selection finished player="
                + (gm.PrimaryPlayer != null ? gm.PrimaryPlayer.characterIdentity.ToString() : "null"));
        }

        private IEnumerator WalkToPointCR(GameManager gm, PlayerController player, Vector2 target, float timeout, string tag)
        {
            float start = Time.realtimeSinceStartup;
            Vector2 lastPos = player.CenterPosition;
            float lastMove = start;
            while (Time.realtimeSinceStartup - start < timeout && gm.IsFoyer && !gm.IsLoadingLevel && player != null)
            {
                Vector2 pos = player.CenterPosition;
                Vector2 delta = target - pos;
                if (delta.magnitude <= 0.6f) break;

                Vector2 dir = delta.normalized;
                float stuck = Time.realtimeSinceStartup - lastMove;
                if (stuck > 0.6f)
                {
                    // Slide around a blocking prop/wall.
                    dir = new Vector2(-dir.y, dir.x);
                }

                if (Vector2.Distance(pos, lastPos) > 0.08f)
                {
                    lastPos = pos;
                    lastMove = Time.realtimeSinceStartup;
                }

                player.usingForcedInput = true;
                player.forcedInput = dir;
                yield return null;
            }

            if (player != null)
            {
                player.usingForcedInput = false;
                player.forcedInput = Vector2.zero;
                Logger.LogInfo("[BOOT] walk " + tag + " pos=" + player.CenterPosition
                    + " loading=" + gm.IsLoadingLevel + " isFoyer=" + gm.IsFoyer);
            }
        }

        private IEnumerator WalkIntoGungeonDoorCR(GameManager gm, PlayerController player)
        {
            if (gm == null || player == null) yield break;

            FoyerGungeonDoor door = null;
            FoyerGungeonDoor[] doors = UnityEngine.Object.FindObjectsOfType<FoyerGungeonDoor>();
            for (int i = 0; i < doors.Length; i++)
            {
                FoyerGungeonDoor d = doors[i];
                if (d == null) continue;
                if (d.LoadsCharacterSelect || d.LoadsCustomLevel || d.southernDoor) continue;
                door = d;
                break;
            }

            if (door == null)
            {
                Logger.LogInfo("[BOOT] Gungeon door not found");
                yield break;
            }

            Vector3 dp = door.transform.position;
            Vector2 doorPos = new Vector2(dp.x, dp.y);
            // User-verified path: stage to the right/below the door, then move up through it.
            Vector2 staging = doorPos + new Vector2(2.8f, -1.1f);
            Vector2 above = doorPos + new Vector2(2.8f, 3.0f);
            Logger.LogInfo("[BOOT] walking to door staging=" + staging + " above=" + above);
            gm.PreventPausing = true;
            player.CurrentInputState = PlayerInputState.AllInput;

            yield return StartCoroutine(WalkToPointCR(gm, player, staging, 10f, "staging"));
            if (gm.IsFoyer && !gm.IsLoadingLevel)
            {
                yield return StartCoroutine(WalkToPointCR(gm, player, above, 8f, "through-door"));
            }

            player.usingForcedInput = false;
            player.forcedInput = Vector2.zero;
            gm.PreventPausing = false;
            Logger.LogInfo("[BOOT] door walk finished loading=" + gm.IsLoadingLevel + " isFoyer=" + gm.IsFoyer);
        }

        private IEnumerator TrainingBootCR()
        {
            if (_bootRunning || _bootDone) yield break;
            _bootRunning = true;
            if (_bootInvulnerable) ArenaController.SetTestMode(true);
            Logger.LogInfo("[BOOT] started invulnerable=" + _bootInvulnerable);
            float deadline = Time.realtimeSinceStartup + 180f;
            float lastSelectRequest = -999f;

            while (Time.realtimeSinceStartup < deadline)
            {
                GameManager gm = GameManager.Instance;
                Foyer foyer = Foyer.Instance;
                if (gm == null || foyer == null)
                {
                    yield return new WaitForSecondsRealtime(0.5f);
                    continue;
                }

                if (!gm.IsFoyer && ArenaController.IsInDungeon() && gm.PrimaryPlayer != null)
                {
                    ArenaController.Setup(gm.PrimaryPlayer);
                    Logger.LogInfo("[BOOT] READY (already in dungeon) player=" + gm.PrimaryPlayer.characterIdentity + " seed=" + gm.CurrentRunSeed);
                    _bootDone = true;
                    _bootRunning = false;
                    yield break;
                }

                FoyerCharacterSelectFlag[] flags = UnityEngine.Object.FindObjectsOfType<FoyerCharacterSelectFlag>();
                if (flags == null || flags.Length == 0)
                {
                    if (Foyer.DoMainMenu && Time.realtimeSinceStartup - lastSelectRequest > 10f)
                    {
                        lastSelectRequest = Time.realtimeSinceStartup;
                        Logger.LogInfo("[BOOT] main menu -> request character select");
                        gm.LoadCharacterSelect(false, false);
                    }
                    yield return new WaitForSecondsRealtime(0.5f);
                    continue;
                }

                int broken = DisableBrokenSelectIdleDoers();
                if (broken > 0)
                {
                    Logger.LogInfo("[BOOT] disabled broken select_idle doers=" + broken);
                }

                if (gm.PrimaryPlayer == null)
                {
                    // Option 1: automate the normal character-select UI. Do NOT call
                    // Foyer.OnSelectedCharacter directly (it caused gun local offset).
                    yield return StartCoroutine(SelectPilotByUiCR());
                }

                if (gm.PrimaryPlayer == null)
                {
                    Logger.LogInfo("[BOOT] player not ready yet");
                    yield return new WaitForSecondsRealtime(0.5f);
                    continue;
                }

                // OnSelectedCharacter sets PrimaryPlayer before inventory/CurrentGun are ready.
                // Foyer.OnDepartedFoyer() dereferences inventory/CurrentGun, so wait.
                float initWaited = 0f;
                while (initWaited < 5f)
                {
                    PlayerController bootPlayer = gm.PrimaryPlayer;
                    bool ready = bootPlayer != null
                        && bootPlayer.inventory != null
                        && bootPlayer.CurrentGun != null
                        && gm.AllPlayers != null
                        && gm.AllPlayers.Length > 0;
                    if (ready) break;
                    initWaited += Time.unscaledDeltaTime;
                    yield return null;
                }
                yield return new WaitForSecondsRealtime(0.5f);

                // Use the character's real starting gun, not a modded/carried gun from
                // the save (e.g. Knav3), which can have wrong hand offsets.
                if (gm.PrimaryPlayer != null)
                {
                    if (_bootResetGuns)
                    {
                        gm.PrimaryPlayer.ReinitializeGuns();
                        gm.PrimaryPlayer.ProcessHandAttachment();
                        Logger.LogInfo("[BOOT] player guns reset to starting loadout gun="
                            + (gm.PrimaryPlayer.CurrentGun != null ? gm.PrimaryPlayer.CurrentGun.name : "null"));
                    }
                    else
                    {
                        Logger.LogInfo("[BOOT] BootResetGuns=false; keeping selected character loadout gun="
                            + (gm.PrimaryPlayer.CurrentGun != null ? gm.PrimaryPlayer.CurrentGun.name : "null"));
                    }
                }

                gm.IsSelectingCharacter = false;
                GameManager.IsReturningToBreach = false;
                Foyer.DoMainMenu = false;

                if (gm.IsFoyer)
                {
                    if (!ArenaController.IsPilot(gm.PrimaryPlayer))
                    {
                        Logger.LogInfo("[BOOT] non-Pilot player, cannot auto-boot");
                        yield break;
                    }

                    gm.CurrentRunSeed = ArenaController.FixedRunSeed;
                    Logger.LogInfo("[BOOT] fixed run seed applied before door walk: " + ArenaController.FixedRunSeed);
                    yield return StartCoroutine(WalkIntoGungeonDoorCR(gm, gm.PrimaryPlayer));

                    float waitedLoad = 0f;
                    while (!gm.IsLoadingLevel && gm.IsFoyer && waitedLoad < 5f)
                    {
                        waitedLoad += Time.unscaledDeltaTime;
                        yield return null;
                    }
                    if (!gm.IsLoadingLevel && gm.IsFoyer)
                    {
                        Logger.LogInfo("[BOOT] door walk did not load 1-1; stopping auto boot");
                        _bootRunning = false;
                        yield break;
                    }
                    while (gm.IsLoadingLevel)
                    {
                        yield return null;
                    }
                    yield return new WaitForSecondsRealtime(1f);
                }

                if (ArenaController.IsInDungeon() && gm.PrimaryPlayer != null)
                {
                    ArenaController.Setup(gm.PrimaryPlayer);
                    yield return new WaitForSecondsRealtime(1f);
                    ArenaController.RepairPlayer(gm.PrimaryPlayer);
                    ArenaController.EngageSpawned();
                    yield return new WaitForSecondsRealtime(1f);
                    ApplyTrainingWindow();
                    ArenaController.LogRoomInfo("BOOT");
                    int activeBullets;
                    int enemyBullets;
                    ArenaController.CountActiveProjectiles(out activeBullets, out enemyBullets);
                    Logger.LogInfo("[BOOT] READY player=" + gm.PrimaryPlayer.characterIdentity
                        + " seed=" + gm.CurrentRunSeed
                        + " bulletsActive=" + activeBullets + " enemyBullets=" + enemyBullets);
                    _bootDone = true;
                    _bootRunning = false;
                    yield break;
                }

                yield return new WaitForSecondsRealtime(0.5f);
            }

            Logger.LogInfo("[BOOT] timed out");
            _bootRunning = false;
        }

        private int DisableBrokenSelectIdleDoers()
        {
            FoyerCharacterSelectFlag[] flags = UnityEngine.Object.FindObjectsOfType<FoyerCharacterSelectFlag>();
            if (flags == null) return 0;

            int disabled = 0;
            for (int i = 0; i < flags.Length; i++)
            {
                FoyerCharacterSelectFlag flag = flags[i];
                if (flag == null) continue;
                CharacterSelectIdleDoer doer = flag.GetComponent<CharacterSelectIdleDoer>();
                if (doer == null || !doer.enabled) continue;

                tk2dSpriteAnimator animator = flag.GetComponent<tk2dSpriteAnimator>();
                if (animator == null || animator.Library == null) continue;
                if (animator.Library.GetClipByName("select_idle") == null)
                {
                    doer.enabled = false;
                    disabled++;
                    Logger.LogInfo("[BOOT] disabled broken idle doer: " + flag.CharacterPrefabPath);
                }
            }
            return disabled;
        }

        private static FoyerCharacterSelectFlag FindPilotFlag()
        {
            FoyerCharacterSelectFlag[] flags = UnityEngine.Object.FindObjectsOfType<FoyerCharacterSelectFlag>();
            if (flags == null) return null;
            string pilotPath = CharacterSelectController.GetCharacterPathFromIdentity(PlayableCharacters.Pilot);
            for (int i = 0; i < flags.Length; i++)
            {
                FoyerCharacterSelectFlag flag = flags[i];
                if (flag != null && flag.CharacterPrefabPath == pilotPath && flag.CanBeSelected())
                {
                    return flag;
                }
            }
            return null;
        }

        private void StartArenaSetup(PlayerController player)
        {
            // At character select (PrimaryPlayer == null), force Pilot via the normal selection flow.
            if (ArenaController.ForcePilotAtCharacterSelect())
            {
                return;
            }

            GameManager gm = GameManager.Instance;
            if (gm == null)
            {
                Logger.LogInfo("[S1-A] setup failed: no GameManager");
                return;
            }

            if (gm.IsFoyer && (gm.IsSelectingCharacter || GameManager.IsReturningToBreach))
            {
                gm.IsSelectingCharacter = false;
                GameManager.IsReturningToBreach = false;
                Logger.LogInfo("[S1-A] cleared stale Foyer selecting/returning flags");
                player = GetPlayer();
            }

            if (player == null)
            {
                Logger.LogInfo("[S1-A] setup ignored: no player (menu/character select/loading)");
                return;
            }

            if (gm.IsFoyer)
            {
                if (!ArenaController.IsPilot(player))
                {
                    Logger.LogInfo("[S1-A] refused: current character=" + player.characterIdentity + ", require Pilot. Return to character select and press F4.");
                    return;
                }
                if (ArenaController.StartFirstFloorFromFoyer())
                {
                    _pendingArenaSetup = true;
                    _pendingArenaPhase = 0;
                    _pendingArenaDeadline = Time.unscaledTime + 25f;
                    Logger.LogInfo("[S1-A] waiting for 1-1 load...");
                }
                return;
            }

            if (ArenaController.Setup(player))
            {
                _arenaCheckAt = Time.unscaledTime + 1f;
            }
        }

        private void TickArenaSetup(PlayerController player)
        {
            if (!_pendingArenaSetup) return;

            GameManager gm = GameManager.Instance;
            if (gm == null || Time.unscaledTime > _pendingArenaDeadline)
            {
                Logger.LogInfo("[S1-A] pending setup timed out/cancelled");
                _pendingArenaSetup = false;
                return;
            }

            if (_pendingArenaPhase == 0)
            {
                if (gm.IsLoadingLevel)
                {
                    _pendingArenaPhase = 1;
                    Logger.LogInfo("[S1-A] floor loading detected");
                }
                return;
            }

            if (_pendingArenaPhase == 1 && !gm.IsLoadingLevel)
            {
                _pendingArenaSetup = false;
                if (!ArenaController.IsInDungeon())
                {
                    Logger.LogInfo("[S1-A] load finished but not in a dungeon");
                    return;
                }

                PlayerController p = gm.PrimaryPlayer;
                if (ArenaController.Setup(p))
                {
                    _arenaCheckAt = Time.unscaledTime + 1f;
                }
            }
        }

        private void TickArenaCheck(PlayerController player)
        {
            if (_arenaCheckAt <= 0f || Time.unscaledTime < _arenaCheckAt) return;
            _arenaCheckAt = 0f;
            ArenaController.LogCounts(player, "1s-after-setup");
            ArenaController.LogRoomInfo("1s-after-setup");
        }

        private void StartConsistencyTest()
        {
            if (_consistencyRunning)
            {
                Logger.LogInfo("[S1-A] consistency test already running");
                return;
            }
            StartCoroutine(ConsistencyTestCR(20));
        }

        private IEnumerator ConsistencyTestCR(int cycles)
        {
            _consistencyRunning = true;
            GameManager gm = GameManager.Instance;
            if (gm == null)
            {
                Logger.LogInfo("[S1-A] consistency test: no GameManager");
                _consistencyRunning = false;
                yield break;
            }

            ArenaController.SetTestMode(true);

            if (gm.IsFoyer)
            {
                gm.IsSelectingCharacter = false;
                GameManager.IsReturningToBreach = false;
                if (!ArenaController.StartFirstFloorFromFoyer())
                {
                    Logger.LogInfo("[S1-A] consistency test: cannot start 1-1 (need Pilot)");
                    ArenaController.SetTestMode(false);
                    _consistencyRunning = false;
                    yield break;
                }

                Logger.LogInfo("[S1-A] consistency test: waiting for 1-1 load");
                float waited = 0f;
                while (!gm.IsLoadingLevel && waited < 3f)
                {
                    waited += Time.unscaledDeltaTime;
                    yield return null;
                }
                while (gm.IsLoadingLevel)
                {
                    yield return null;
                }
                yield return new WaitForSecondsRealtime(1f);
            }

            if (!ArenaController.IsInDungeon())
            {
                Logger.LogInfo("[S1-A] consistency test: not in dungeon");
                ArenaController.SetTestMode(false);
                _consistencyRunning = false;
                yield break;
            }

            int ok = 0;
            for (int i = 1; i <= cycles; i++)
            {
                PlayerController p = GetPlayer();
                if (!ArenaController.Setup(p))
                {
                    Logger.LogInfo("[S1-A] consistency test: setup failed at " + i);
                    break;
                }
                ok++;

                yield return new WaitForSecondsRealtime(0.3f);
                ArenaController.ClearSpawned(GetPlayer());
                yield return new WaitForSecondsRealtime(0.7f);
            }

            ArenaController.SetTestMode(false);
            Logger.LogInfo("[S1-A] consistency test DONE cycles=" + ok + "/" + cycles);
            _consistencyRunning = false;
        }

        private void StartSoftResetTest()
        {
            if (_softResetRunning)
            {
                Logger.LogInfo("[S1-B] soft reset test already running");
                return;
            }
            StartCoroutine(SoftResetTestCR(20));
        }

        private IEnumerator SoftResetTestCR(int cycles)
        {
            _softResetRunning = true;
            GameManager gm = GameManager.Instance;
            if (gm == null)
            {
                Logger.LogInfo("[S1-B] soft reset test: no GameManager");
                _softResetRunning = false;
                yield break;
            }

            ArenaController.SetTestMode(true);

            if (gm.IsFoyer)
            {
                gm.IsSelectingCharacter = false;
                GameManager.IsReturningToBreach = false;
                if (!ArenaController.StartFirstFloorFromFoyer())
                {
                    Logger.LogInfo("[S1-B] soft reset test: cannot start 1-1 (need Pilot)");
                    ArenaController.SetTestMode(false);
                    _softResetRunning = false;
                    yield break;
                }

                float waited = 0f;
                while (!gm.IsLoadingLevel && waited < 3f)
                {
                    waited += Time.unscaledDeltaTime;
                    yield return null;
                }
                while (gm.IsLoadingLevel)
                {
                    yield return null;
                }
                yield return new WaitForSecondsRealtime(1f);
            }

            if (!ArenaController.IsInDungeon())
            {
                Logger.LogInfo("[S1-B] soft reset test: not in dungeon");
                ArenaController.SetTestMode(false);
                _softResetRunning = false;
                yield break;
            }

            int ok = 0;
            for (int i = 1; i <= cycles; i++)
            {
                PlayerController p = FindAnyPlayer();
                if (!ArenaController.SoftReset(p))
                {
                    Logger.LogInfo("[S1-B] soft reset failed at " + i);
                    break;
                }
                ok++;
                // Let the 3 Bullet Kin spawn/shoot so the next reset proves projectile cleanup.
                yield return new WaitForSecondsRealtime(1f);
            }

            ArenaController.SetTestMode(false);
            Logger.LogInfo("[S1-B] soft reset test DONE cycles=" + ok + "/" + cycles);
            _softResetRunning = false;
        }

        private void TickTcp(PlayerController player)
        {
            if (_tcp == null) return;
            // Training mode owns forced-input injection. When off, never drive the player.
            if (!TrainingEnabled)
            {
                ResetHumanTeleop("training-off");
                if (_tcpWasConnected)
                {
                    ClearTcpAction(player);
                    _tcpWasConnected = false;
                }
                return;
            }

            float now = Time.unscaledTime;
            if (_forceFireDownUntil > 0f && now >= _forceFireDownUntil)
            {
                player.forceFireDown = false;
                _forceFireDownUntil = 0f;
            }
            if (_forceFireUpUntil > 0f && now >= _forceFireUpUntil)
            {
                player.forceFireUp = false;
                _forceFireUpUntil = 0f;
            }

            if (!_tcp.HasClient)
            {
                ProjectileCourse.End(true);
                ResetHumanTeleop("tcp-disconnect");
                if (_tcpWasConnected)
                {
                    ClearTcpAction(player);
                    _tcpWasConnected = false;
                    _nextDecisionTime = 0f;
                }
                return;
            }

            // A queued reset or human-mode change must never clear a manual pause.
            if (GamePaused()) return;

            // ADR-034: initialize the decision clock when a client connects.
            // A stale deadline from a previous session must never cause a burst.
            if (!_tcpWasConnected)
            {
                _nextDecisionTime = Time.time + DecisionInterval;
                _lastPublishedActionSeq = int.MinValue;
                Logger.LogInfo("[S3-A] decision clock started hz=15 interval="
                    + DecisionInterval.ToString("F4", CultureInfo.InvariantCulture)
                    + " timescale=" + Time.timeScale.ToString("F2", CultureInfo.InvariantCulture));
            }
            _tcpWasConnected = true;

            // ADR-034: EVERY frame consumes the latest action and applies it;
            // the 15 Hz gate below applies ONLY to observation publication.
            // The old `Time.frameCount % 4` produced ~46 Hz at ~185 fps.
            TcpAction action;
            if (_tcp.TryGetAction(out action))
            {
                // ADR-065: action.human=1 switches to read-only human teleop. The
                // mode is only toggled by the TCP client (never implicit); on the
                // ON transition we clear any forced input left by a prior session.
                // ADR-070: action.takeover=1 (with human=1) enables hybrid DAgger
                // takeover: policy drives unless the human presses a move key.
                bool wantHuman = action.Human != 0;
                bool wantTakeover = wantHuman && action.Takeover != 0;
                if (wantHuman != _humanTeleop || wantTakeover != _humanTakeover)
                {
                    bool wasHuman = _humanTeleop;
                    _humanTeleop = wantHuman;
                    _humanTakeover = wantTakeover;
                    _takeoverActive = false;
                    _humanRollLatched = false;
                    _humanX = 0f;
                    _humanY = 0f;
                    if (wantHuman && !wasHuman) ClearTcpAction(player);
                    ApplyTrainingTimescale();
                    Logger.LogInfo("[MODE] HumanTeleop=" + (wantHuman ? "ON" : "OFF")
                        + " takeover=" + (wantTakeover ? "ON" : "OFF")
                        + " reason=tcp-human seq=" + action.Seq);
                }

                if (action.Reset != 0 && action.Seq != _lastResetSeq)
                {
                    BodyProbe.End();
                    DamageProbe.End();
                    // ADR-136/137: optional per-reset roster (absent keeps config).
                    // 0 = 3 Kin, 1 = 3 Kin + 1 Red, 2 = 2 Kin + 2 Red, 3 = 2 Red only.
                    if (action.RedShotgun >= 0)
                    {
                        if (action.RedShotgun == 3)
                        {
                            ArenaController.RosterMode = 3;
                            ArenaController.RedShotgunEnabled = true;
                            Logger.LogInfo("[S1-D] roster mode=3 (2 Red only) seq=" + action.Seq);
                        }
                        else if (action.RedShotgun == 2)
                        {
                            ArenaController.RosterMode = 2;
                            ArenaController.RedShotgunEnabled = true;
                            Logger.LogInfo("[S1-D] roster mode=2 (2 Kin + 2 Red) seq=" + action.Seq);
                        }
                        else
                        {
                            bool red = action.RedShotgun == 1;
                            ArenaController.RedShotgunEnabled = red;
                            ArenaController.RosterMode = -1;
                            Logger.LogInfo("[S1-D] roster red_shotgun=" + (red ? "ON" : "OFF")
                                + " seq=" + action.Seq);
                        }
                    }
                    _rollEvidence.Reset(action.ShotProbe, action.ShotVelocityV1);
                    _lastResetSeq = action.Seq;
                    ProjectileCourse.End();
                    bool course = action.SingleShot || action.Wall;
                    bool resetOk = ArenaController.IsInDungeon() &&
                        ArenaController.SoftReset(player, course, action.RedLayout, action.MixedEval, action.MixedExtra);
                    if (resetOk && course) resetOk = ProjectileCourse.Begin(player, action.Seq, action.Wall);
                    if (resetOk && action.RedTrap)
                        resetOk = ProjectileCourse.BeginTimed(player, action.Seq, Time.time, action.TrapSides,
                            action.MixedEval && action.BodyProbe);
                    _tcpResetAckSeq = action.Seq;
                    _tcpResetOk = resetOk;
                    _attackProbe = resetOk && action.AttackProbe;
                    // Terrain is a read-only property of the room, so it does not depend on the reset succeeding.
                    _terrainProbe = action.TerrainProbe;
                    if (resetOk && action.BodyProbe) BodyProbe.Begin(player);
                    if (resetOk && action.DamageProbe) DamageProbe.Begin(player, action.Seq, action.BodyProbe);
                    Logger.LogInfo("[S1-D] TCP reset seq=" + action.Seq + " ok=" + resetOk);
                }

                DamageProbe.ActionSeq = action.Seq;
                if (_tcpResetOk && action.Reset == 0)
                    ProjectileCourse.Tick(action.Seq, Time.time);
                if ((action.FireCourse || action.FireWall) && _tcpResetOk && !ProjectileCourse.Timed)
                    ProjectileCourse.Fire(action.Seq, action.FireWall);
                if (_humanTeleop)
                {
                    // ADR-065: never call ApplyTcpAction in human mode; the game's
                    // own input drives the player. ADR-070 hybrid: policy still
                    // drives whenever the human is not pressing a move key.
                    SampleHumanInput(player);
                    if (_humanTakeover)
                    {
                        bool pressing = _humanX * _humanX + _humanY * _humanY
                            >= HumanDeadzone * HumanDeadzone;
                        if (pressing)
                        {
                            _takeoverActive = true;
                            player.usingForcedInput = false;
                            player.forcedInput = Vector2.zero;
                            player.CurrentInputState = PlayerInputState.AllInput;
                        }
                        else
                        {
                            _takeoverActive = false;
                            ApplyTcpAction(player, action);
                        }
                    }
                }
                else
                {
                    ApplyTcpAction(player, action);
                }
                _lastAction = action;
                _hasLastAction = true;
            }
            else if (_humanTeleop)
            {
                SampleHumanInput(player);
                if (_humanTakeover)
                {
                    bool pressing = _humanX * _humanX + _humanY * _humanY
                        >= HumanDeadzone * HumanDeadzone;
                    if (pressing)
                    {
                        // Human pressed between two 15 Hz policy packets: take over
                        // immediately instead of waiting for the next TCP action.
                        _takeoverActive = true;
                        player.usingForcedInput = false;
                        player.forcedInput = Vector2.zero;
                        player.CurrentInputState = PlayerInputState.AllInput;
                    }
                    else if (_takeoverActive)
                    {
                        // Just released between packets: restore policy control
                        // with the last received action.
                        _takeoverActive = false;
                        if (_hasLastAction) ApplyTcpAction(player, _lastAction);
                    }
                }
            }

            float gameNow = Time.time; // scaled: 2x -> 15 decisions per GAME second
            if (gameNow >= _nextDecisionTime)
            {
                // Assignment, never +=: a stalled frame (or a timeScale=0 freeze)
                // drops missed ticks instead of replaying them in a burst.
                _nextDecisionTime = gameNow + DecisionInterval;
                // ADR-138: one observation per applied action. If a frame stall
                // (GC/scheduling) delayed the next action, publishing the same
                // last_action_seq again produced a stale ACK plus a seq gap that
                // aborted long (180s) episodes. Reset actions are the exception:
                // the client waits for post-hit invuln/rolling to clear before
                // sending another action, so keep publishing those wait frames.
                int appliedSeq = _hasLastAction ? _lastAction.Seq : -1;
                bool resetWaitFrames = _hasLastAction && _lastAction.Reset != 0;
                if (appliedSeq != _lastPublishedActionSeq || resetWaitFrames)
                {
                    _lastPublishedActionSeq = appliedSeq;
                    _tcp.PublishObservation(BuildObservation(player));
                }
            }
        }

        private void ApplyTcpAction(PlayerController player, TcpAction action)
        {
            Vector2 move = Dir8(action.Move);
            player.usingForcedInput = true;
            player.forcedInput = move;

            Vector2 aim = Dir16(action.Aim);
            player.forceAimPoint = player.CenterPosition + aim * 10f;

            bool shoot = action.Shoot != 0;
            if (shoot && !_prevShoot)
            {
                player.forceFireDown = true;
                _forceFireDownUntil = Time.unscaledTime + 0.1f;
            }
            player.forceFire = shoot;
            if (!shoot && _prevShoot)
            {
                player.forceFireUp = true;
                _forceFireUpUntil = Time.unscaledTime + 0.1f;
            }

            if (action.Roll != 0 && !_prevRoll && !player.IsDodgeRolling)
            {
                Vector2 rollDir = move != Vector2.zero ? move : aim;
                bool vulnerable = player.healthHaver != null && player.healthHaver.IsVulnerable
                    && !player.healthHaver.PreventAllDamage;
                if (player.ForceStartDodgeRoll(rollDir))
                    _rollEvidence.Start(player, vulnerable);
            }

            player.CurrentInputState = PlayerInputState.AllInput;
            _prevShoot = shoot;
            _prevRoll = action.Roll != 0;
        }

        private void ClearTcpAction(PlayerController player)
        {
            BodyProbe.End();
            DamageProbe.End();
            ProjectileCourse.End();
            _rollEvidence.Reset();
            player.usingForcedInput = false;
            player.forcedInput = Vector2.zero;
            player.forceFire = false;
            player.forceFireDown = false;
            player.forceFireUp = false;
            player.forceAimPoint = null;
            _prevShoot = false;
            _prevRoll = false;
            _forceFireDownUntil = 0f;
            _forceFireUpUntil = 0f;
            _lastResetSeq = -1;
            _hasLastAction = false;
            _tcpResetAckSeq = -1;
            _tcpResetOk = false;
            _attackProbe = false;
            _terrainProbe = false;
            Logger.LogInfo("[S1-C] client gone; cleared TCP action overrides");
        }

        // ADR-065: map the continuous game move vector to the frozen Dir8 index
        // (same enum as Dir8(): 1=up, 2=up-right, 3=right, ...). Vectors shorter
        // than HumanDeadzone map to 0 (no move).
        private static int QuantizeDir8(float x, float y)
        {
            if (x * x + y * y < HumanDeadzone * HumanDeadzone) return 0;
            float angle = Mathf.Atan2(y, x) * Mathf.Rad2Deg; // 0=+x, CCW positive
            int sector = Mathf.RoundToInt(angle / 45f);
            if (sector < 0) sector += 8;
            switch (sector % 8)
            {
                case 0: return 3;
                case 1: return 2;
                case 2: return 1;
                case 3: return 8;
                case 4: return 7;
                case 5: return 6;
                case 6: return 5;
                default: return 4;
            }
        }

        // ADR-065: read-only sampling of the human's real input while the TCP
        // client negotiated human teleop. Never writes player input.
        private void SampleHumanInput(PlayerController player)
        {
            try
            {
                int pid = player != null ? player.PlayerIDX : 0;
                if (pid < 0) pid = 0;
                BraveInput bi = BraveInput.GetInstanceForPlayer(pid);
                GungeonActions actions = bi != null ? bi.ActiveActions : null;
                if (actions == null)
                {
                    _humanX = 0f;
                    _humanY = 0f;
                    return;
                }
                if (actions.Move != null)
                {
                    Vector2 v = actions.Move.Vector;
                    _humanX = v.x;
                    _humanY = v.y;
                }
                if (actions.DodgeRollAction != null && actions.DodgeRollAction.IsPressed)
                {
                    _humanRollLatched = true;
                }
            }
            catch (Exception ex)
            {
                // Never let input sampling break the game loop.
                _humanX = 0f;
                _humanY = 0f;
                if (Time.realtimeSinceStartup - _lastHumanErrorLog > 5f)
                {
                    _lastHumanErrorLog = Time.realtimeSinceStartup;
                    Logger.LogWarning("[ADR-065] human input sample failed: " + ex.Message);
                }
            }
        }

        private string BuildObservation(PlayerController player)
        {
            // ADR-050: every observed step validates arena membership. An escape is
            // counted/logged; the obs schema is unchanged (no new field).
            ArenaController.ValidateArenaMembership(player);
            StringBuilder sb = new StringBuilder(8192);
            Vector2 pos = player.CenterPosition;
            HealthHaver hh = player.healthHaver;

            sb.Append("{\"version\":2,\"seq\":").Append(_obsSeq++)
              .Append(",\"frame\":").Append(Time.frameCount)
              .Append(",\"time\":").Append(F(Time.time))
              .Append(",\"player\":{");
            sb.Append("\"x\":").Append(F(pos.x))
              .Append(",\"y\":").Append(F(pos.y))
              .Append(",\"hp\":").Append(F(hh != null ? hh.GetCurrentHealth() : -1f))
              .Append(",\"max_hp\":").Append(F(hh != null ? hh.GetMaxHealth() : -1f))
              .Append(",\"armor\":").Append(F(hh != null ? hh.Armor : 0f))
              .Append(",\"blanks\":").Append(player.Blanks)
              .Append(",\"coins\":").Append(player.carriedConsumables != null ? player.carriedConsumables.Currency : 0)
              .Append(",\"keys\":").Append(player.carriedConsumables != null ? player.carriedConsumables.KeyBullets : 0)
              .Append(",\"curse\":").Append(F(player.stats != null ? player.stats.GetStatValue(PlayerStats.StatType.Curse) : 0f))
              .Append(",\"ammo\":").Append(player.CurrentGun != null ? player.CurrentGun.CurrentAmmo : 0)
              .Append(",\"max_ammo\":").Append(player.CurrentGun != null ? player.CurrentGun.AdjustedMaxAmmo : 0)
              .Append(",\"gun_id\":").Append(player.CurrentGun != null ? player.CurrentGun.PickupObjectId : -1)
              .Append(",\"speed\":").Append(F(player.specRigidbody != null ? player.specRigidbody.Velocity.magnitude : 0f))
              .Append(",\"reloading\":").Append(player.CurrentGun != null && player.CurrentGun.IsReloading ? "true" : "false")
              .Append(",\"rolling\":").Append(player.IsDodgeRolling ? "true" : "false")
              .Append(",\"dodge_cd\":").Append(F(player.IsDodgeRolling ? 1f : 0f))
              .Append(",\"invuln\":").Append(hh != null && !hh.IsVulnerable ? "true" : "false")
              .Append(",\"vx\":").Append(F(player.specRigidbody != null ? player.specRigidbody.Velocity.x : 0f))
              .Append(",\"vy\":").Append(F(player.specRigidbody != null ? player.specRigidbody.Velocity.y : 0f))
              .Append(",\"is_firing\":").Append(player.IsFiring ? "true" : "false");
            BodyProbe.AppendPlayer(sb, player);
            sb.Append("}");

            RoomHandler room = player.CurrentRoom;
            int roomAll = room != null ? room.GetActiveEnemiesCount(RoomHandler.ActiveEnemyType.All) : -1;
            int roomClear = room != null ? room.GetActiveEnemiesCount(RoomHandler.ActiveEnemyType.RoomClear) : -1;
            bool roomCleared = room != null && roomClear == 0;
            sb.Append(",\"room\":{");
            sb.Append("\"all\":").Append(roomAll)
              .Append(",\"clear\":").Append(roomClear)
              .Append(",\"sealed\":").Append(room != null && room.IsSealed ? "true" : "false")
              .Append(",\"cleared\":").Append(roomCleared ? "true" : "false")
              .Append(",\"room_type\":\"").Append(room != null && room.area != null ? room.area.PrototypeRoomCategory.ToString() : "UNKNOWN")
              .Append("\",\"floor\":").Append(GameManager.Instance != null ? GameManager.Instance.CurrentFloor : -1)
              .Append(",\"base_x\":").Append(room != null && room.area != null ? room.area.basePosition.x : 0)
              .Append(",\"base_y\":").Append(room != null && room.area != null ? room.area.basePosition.y : 0)
              .Append(",\"dims_x\":").Append(room != null && room.area != null ? room.area.dimensions.x : 0)
              .Append(",\"dims_y\":").Append(room != null && room.area != null ? room.area.dimensions.y : 0)
              // ADR-051: additive arena-membership evidence for the eval chain.
              // schema stays version=2; existing fields are untouched so old
              // consumers and old checkpoints remain compatible.
              .Append(",\"fixed\":").Append(ArenaController.IsFixedArenaReady ? "true" : "false")
              .Append(",\"escape_count\":").Append(ArenaController.ArenaEscapeCount)
              .Append(",\"walls\":[");
            if (room != null)
            {
                IntVector2 wallBase;
                IntVector2 wallDims;
                List<IntVector2> walls = ArenaController.GetWallCells(room, out wallBase, out wallDims);
                for (int i = 0; i < walls.Count; i++)
                {
                    if (i > 0) sb.Append(',');
                    sb.Append('[').Append(walls[i].x).Append(',').Append(walls[i].y).Append(']');
                }
            }
            sb.Append(']');
            if (_terrainProbe)
            {
                IntVector2 terrainBase = room != null && room.area != null ? room.area.basePosition : IntVector2.Zero;
                IntVector2 terrainDims = room != null && room.area != null ? room.area.dimensions : IntVector2.Zero;
                TerrainProbe.AppendCurrent(sb, room, terrainBase, terrainDims);
            }
            sb.Append(",\"enemies\":[");

            if (room != null)
            {
                List<AIActor> enemies = room.GetActiveEnemies(RoomHandler.ActiveEnemyType.All);
                if (enemies != null)
                {
                    bool first = true;
                    for (int i = 0; i < enemies.Count; i++)
                    {
                        AIActor actor = enemies[i];
                        if (actor == null) continue;
                        HealthHaver ah = actor.healthHaver;
                        Vector2 velocity = actor.specRigidbody != null ? actor.specRigidbody.Velocity : Vector2.zero;
                        float radius = actor.specRigidbody != null ? actor.specRigidbody.UnitDimensions.x * 0.5f : 0.5f;
                        if (!first) sb.Append(',');
                        first = false;
                        sb.Append("{\"x\":").Append(F(actor.CenterPosition.x))
                          .Append(",\"y\":").Append(F(actor.CenterPosition.y))
                          .Append(",\"vx\":").Append(F(velocity.x))
                          .Append(",\"vy\":").Append(F(velocity.y))
                          .Append(",\"radius\":").Append(F(radius))
                          .Append(",\"hp\":").Append(F(ah != null ? ah.GetCurrentHealth() : -1f))
                          .Append(",\"max_hp\":").Append(F(ah != null ? ah.GetMaxHealth() : -1f))
                          .Append(",\"guid\":\"").Append(actor.EnemyGuid ?? "").Append("\"");
                        BodyProbe.AppendEnemy(sb, actor);
                        if (_attackProbe) AppendGunObservation(sb, actor);
                        sb.Append('}');
                    }
                }
            }
            sb.Append("]}");

            BodyProbe.AppendVersion(sb);
            if (_attackProbe) sb.Append(",\"attack_version\":1");
            int projectileCount = 0;
            int enemyProjectiles = 0;
            int projectileItems = 0;
            sb.Append(",\"projectiles\":{\"count\":");
            // Count first, then emit the active enemy projectile list.
            var projectiles = StaticReferenceManager.AllProjectiles;
            for (int i = 0; i < projectiles.Count; i++)
            {
                Projectile p = projectiles[i];
                if (!IsActiveProjectile(p)) continue;
                projectileCount++;
                if (p.Owner is AIActor) enemyProjectiles++;
            }
            sb.Append(projectileCount).Append(",\"enemy\":").Append(enemyProjectiles).Append(",\"items\":[");
            for (int i = 0; i < projectiles.Count; i++)
            {
                Projectile p = projectiles[i];
                if (!IsActiveProjectile(p) || (!(p.Owner is AIActor) && !ProjectileCourse.Owns(p))) continue;
                DamageProbe.Visible(p);
                Vector2 velocity = _rollEvidence.Velocity.Read(p);
                float radius = p.specRigidbody != null ? p.specRigidbody.UnitDimensions.x * 0.5f : 0.15f;
                if (projectileItems > 0) sb.Append(',');
                projectileItems++;
                sb.Append("{\"x\":").Append(F(p.transform.position.x))
                  .Append(",\"y\":").Append(F(p.transform.position.y))
                  .Append(",\"vx\":").Append(F(velocity.x))
                  .Append(",\"vy\":").Append(F(velocity.y))
                  .Append(",\"radius\":").Append(F(radius));
                if (ProjectileCourse.Owns(p)) sb.Append(",\"course_id\":").Append(p.GetInstanceID());
                else if (_attackProbe && p.Owner is AIActor)
                    sb.Append(",\"shot_id\":").Append(p.GetInstanceID())
                      .Append(",\"source_id\":").Append(((AIActor)p.Owner).GetInstanceID());
                sb.Append("}");
            }
            sb.Append(']');
            if (_rollEvidence.Velocity.Enabled)
                sb.Append(",\"velocity_version\":1,\"velocity_ok\":")
                  .Append(_rollEvidence.Velocity.Valid ? "true" : "false");
            sb.Append('}');

            sb.Append(",\"events\":{\"death_count\":").Append(ArenaController.DeathCount);
            _rollEvidence.Append(sb);
            sb.Append("}");
            _rollEvidence.Probe.Append(sb, player);
            ProjectileCourse.Append(sb);

            // ADR-065: additive human teleop input (opt-in; absent when off so
            // policy/eval payloads stay byte-compatible). move is the Dir8
            // quantization of the continuous game input; roll is a latch since
            // the previous published observation.
            if (_humanTeleop)
            {
                int humanMove = QuantizeDir8(_humanX, _humanY);
                sb.Append(",\"human\":{\"active\":true,\"move\":").Append(humanMove)
                  .Append(",\"x\":").Append(F(_humanX))
                  .Append(",\"y\":").Append(F(_humanY))
                  .Append(",\"roll\":").Append(_humanRollLatched ? "1" : "0")
                  // ADR-070 additive hybrid/takeover flags (0 for pure ADR-065).
                  .Append(",\"hybrid\":").Append(_humanTakeover ? "1" : "0")
                  .Append(",\"takeover\":").Append(_takeoverActive ? "1" : "0")
                  .Append("}");
                _humanRollLatched = false;
            }

            sb.Append(",\"last_action_seq\":").Append(_hasLastAction ? _lastAction.Seq : -1);
            sb.Append(",\"last_action_latency_ms\":");
            if (_hasLastAction)
            {
                double ms = (DateTime.UtcNow.Ticks - _lastAction.RecvTicks) / 10000.0;
                sb.Append(ms.ToString("F2", CultureInfo.InvariantCulture));
            }
            else
            {
                sb.Append("-1");
            }
            sb.Append(",\"last_action_parse_ms\":");
            if (_hasLastAction)
            {
                sb.Append(_lastAction.ParseMs.ToString("F3", CultureInfo.InvariantCulture));
            }
            else
            {
                sb.Append("-1");
            }
            sb.Append(",\"reset_ack_seq\":").Append(_tcpResetAckSeq)
              .Append(",\"reset_ok\":").Append(_tcpResetOk ? "true" : "false");
            DamageProbe.Append(sb, player, _obsSeq - 1);
            sb.Append("}");
            return sb.ToString();
        }

        // Diagnostics only. A missing gun or animation must not look like an idle gun.
        private static void AppendGunObservation(StringBuilder sb, AIActor actor)
        {
            AIAnimator animator = actor.aiAnimator;
            sb.Append(",\"actor_id\":").Append(actor.GetInstanceID())
              .Append(",\"facing\":").Append(animator != null && FiniteGunValue(animator.FacingDirection)
                  ? F(animator.FacingDirection) : "null").Append(",\"gun\":");
            AIShooter shooter = actor.aiShooter;
            Gun gun = shooter != null ? shooter.CurrentGun : null;
            if (gun == null || gun.barrelOffset == null)
            {
                sb.Append("null");
                return;
            }
            Vector3 barrel = gun.barrelOffset.position;
            float angle = gun.CurrentAngle;
            if (!FiniteGunValue(barrel.x) || !FiniteGunValue(barrel.y) || !FiniteGunValue(angle))
            {
                sb.Append("null");
                return;
            }
            bool configured = !string.IsNullOrEmpty(gun.enemyPreFireAnimation);
            bool available = configured && gun.spriteAnimator != null
                && gun.spriteAnimator.GetClipByName(gun.enemyPreFireAnimation) != null;
            sb.Append("{\"x\":").Append(F(barrel.x)).Append(",\"y\":").Append(F(barrel.y))
              .Append(",\"angle\":").Append(F(angle))
              .Append(",\"configured\":").Append(configured ? "true" : "false")
              .Append(",\"prefire\":").Append(!available ? "null" : (shooter.IsPreFireComplete ? "false" : "true"))
              .Append(",\"firing\":").Append(gun.IsFiring ? "true" : "false").Append('}');
        }

        private static bool FiniteGunValue(float v)
        {
            return !float.IsNaN(v) && !float.IsInfinity(v);
        }

        internal static bool IsActiveProjectile(Projectile p)
        {
            return p != null
                && p.gameObject != null
                && p.gameObject.activeInHierarchy
                && p.isActiveAndEnabled;
        }

        // ADR-036: a transient NaN/Infinity from the game physics must never be
        // serialized as a bare JSON literal. Emitting 0.000 keeps the v2 schema
        // unchanged and stops bad sensor values from reaching the policy.
        private static string F(float value)
        {
            if (float.IsNaN(value) || float.IsInfinity(value))
            {
                return "0.000";
            }
            return value.ToString("F3", CultureInfo.InvariantCulture);
        }

        private static Vector2 Dir8(int index)
        {
            switch (index)
            {
                case 1: return new Vector2(0f, 1f);
                case 2: return new Vector2(0.7071f, 0.7071f);
                case 3: return new Vector2(1f, 0f);
                case 4: return new Vector2(0.7071f, -0.7071f);
                case 5: return new Vector2(0f, -1f);
                case 6: return new Vector2(-0.7071f, -0.7071f);
                case 7: return new Vector2(-1f, 0f);
                case 8: return new Vector2(-0.7071f, 0.7071f);
                default: return Vector2.zero;
            }
        }

        private static Vector2 Dir16(int index)
        {
            float angle = (index % 16) * 22.5f * Mathf.Deg2Rad;
            return new Vector2(Mathf.Cos(angle), Mathf.Sin(angle));
        }

        private void ToggleTimescale()
        {
            float next = Mathf.Approximately(Time.timeScale, 1f) ? 2f : 1f;
            Time.timeScale = next;
            Logger.LogInfo("[E5-timescale] timescale=" + next.ToString("F1"));
        }

        private void LogProjectileCounts(PlayerController player)
        {
            int findCount = UnityEngine.Object.FindObjectsOfType<Projectile>().Length;
            int staticCount = StaticReferenceManager.AllProjectiles.Count;
            Logger.LogInfo(string.Format(
                "[E4-projectiles] static={0} harmony={1} find={2} added={3} removed={4} room={5}",
                staticCount, TrackedProjectiles.Count, findCount, ProjectilesAdded, ProjectilesRemoved,
                player.CurrentRoom != null ? player.CurrentRoom.GetActiveEnemiesCount(RoomHandler.ActiveEnemyType.All) : -1));

            int shown = 0;
            var list = StaticReferenceManager.AllProjectiles;
            for (int i = 0; i < list.Count && shown < 8; i++)
            {
                Projectile p = list[i];
                if (p == null) continue;
                tk2dBaseSprite s = p.sprite;
                string spriteName = s != null ? s.name : "null";
                string collection = s != null && s.Collection != null ? s.Collection.name : "null";
                string renderer = s != null && s.renderer != null ? s.renderer.enabled.ToString() : "?";
                string alpha = s != null ? s.color.a.ToString("F2") : "?";
                Logger.LogInfo("[E4-p] #" + i
                    + " name=" + p.name
                    + " activeSelf=" + p.gameObject.activeSelf
                    + " activeHierarchy=" + p.gameObject.activeInHierarchy
                    + " enabled=" + p.enabled
                    + " pos=" + Fmt(p.transform.position)
                    + " vel=" + (p.specRigidbody != null ? Fmt(p.specRigidbody.Velocity) : "?")
                    + " sprite=" + spriteName
                    + " collection=" + collection
                    + " renderer=" + renderer
                    + " alpha=" + alpha
                    + " owner=" + (p.Owner != null ? p.Owner.name : "null")
                    + " black=" + p.IsBlackBullet
                    + " collidesPlayer=" + p.collidesWithPlayer);
                shown++;
            }
        }

        private void DumpBulletKinEntries()
        {
            if (!EnemyDatabase.HasInstance)
            {
                Logger.LogInfo("[E3-db] EnemyDatabase not loaded yet");
                return;
            }

            var entries = EnemyDatabase.Instance.Entries;
            int shown = 0;
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < entries.Count; i++)
            {
                EnemyDatabaseEntry e = entries[i];
                if (e == null) continue;
                string n = e.name ?? "";
                if (n.IndexOf("bullet", StringComparison.OrdinalIgnoreCase) < 0 &&
                    n.IndexOf("kin", StringComparison.OrdinalIgnoreCase) < 0)
                {
                    continue;
                }
                sb.AppendLine("  name=" + n + " guid=" + e.myGuid + " normal=" + e.isNormalEnemy);
                shown++;
            }
            Logger.LogInfo("[E3-db] matches=" + shown + "\n" + sb.ToString());
        }

        private static string Fmt(Vector2 v)
        {
            return "(" + v.x.ToString("F2") + "," + v.y.ToString("F2") + ")";
        }

        private static string Fmt(Vector3 v)
        {
            return "(" + v.x.ToString("F2") + "," + v.y.ToString("F2") + "," + v.z.ToString("F2") + ")";
        }
    }

    [HarmonyPatch(typeof(Projectile), "Start")]
    internal static class ProjectileStartPatch
    {
        private static void Postfix(Projectile __instance)
        {
            EtgGymPlugin.TrackAdd(__instance);
        }
    }

    [HarmonyPatch(typeof(Projectile), "OnDespawned")]
    internal static class ProjectileDespawnPatch
    {
        private static void Postfix(Projectile __instance)
        {
            EtgGymPlugin.TrackRemove(__instance);
        }
    }

    [HarmonyPatch(typeof(Projectile), "OnDestroy")]
    internal static class ProjectileDestroyPatch
    {
        private static void Postfix(Projectile __instance)
        {
            EtgGymPlugin.TrackRemove(__instance);
        }
    }

    [HarmonyPatch(typeof(HealthHaver), "Die")]
    internal static class PlayerDeathGuardPatch
    {
        private static bool Prefix(HealthHaver __instance)
        {
            if (!ArenaController.DeathGuardEnabled || __instance == null) return true;

            GameManager gm = GameManager.Instance;
            PlayerController player = gm != null ? gm.PrimaryPlayer : null;
            if (player == null || player.healthHaver != __instance) return true;
            if (!ArenaController.IsInDungeon() || !ArenaController.IsPilot(player)) return true;

            // Die() is called after health reaches 0. Restore a sliver of health and
            // skip the death sequence; the main thread will perform the soft reset.
            __instance.ForceSetCurrentHealth(1f);
            __instance.PreventAllDamage = true;
            ArenaController.RequestDeathReset();
            EtgGymPlugin.LogSource.LogWarning("[S1-B] death intercepted; soft reset queued");
            return false;
        }
    }

    // ADR-029c: focus-loss pause has exactly one entry point — GameManager.OnApplicationFocus(false).
    // Manual Esc goes through the input system and never calls this method, so patching here
    // (unlike patching Pause()) leaves manual pause fully intact. Only training mode + focus
    // loss is suppressed; every other case runs the original method unchanged.
    [HarmonyPatch(typeof(GameManager), "OnApplicationFocus")]
    internal static class FocusPausePatch
    {
        private static bool Prefix(GameManager __instance, bool focusStatus)
        {
            if (focusStatus)
            {
                EtgGymPlugin.LogPixelator("focus-gained");
                return true;
            }
            if (!EtgGymPlugin.TrainingEnabled) return true;

            EtgGymPlugin.LogPixelator("focus-lost-before");
            // Keep the field's semantics: GameManager.PreferPausing setter reads it, and
            // leaving it stale would desync focus state even though we skip Pause().
            Traverse.Create(__instance).Field("m_applicationHasFocus").SetValue(focusStatus);
            EtgGymPlugin.LogPixelator("focus-lost-after");
            return false; // skip Pause() + GameStatsManager.Save()
        }
    }
}
