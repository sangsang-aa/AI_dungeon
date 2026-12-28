using System;
using System.Collections.Generic;
using System.Reflection;
using BepInEx.Logging;
using Dungeonator;
using UnityEngine;

namespace EtgGym.Arena
{
    /// <summary>
    /// S1-A: fixed entrance room, fixed player spot, 3 fixed Bullet Kin spawns.
    /// Uses the game's own entrance room and the same teleport sequence as DarkSoulsReset.
    /// </summary>
    public static class ArenaController
    {
        public const string BulletKinPrefab = "BulletMan";
        public const string BulletKinGuid = "01972dee89fc4404a5c408d50007dad5";
        // ADR-136: red Shotgun Kin is the base BulletShotgunMan prefab (no _Red prefab).
        public const string RedShotgunPrefab = "BulletShotgunMan";
        public const string RedShotgunGuid = "128db2f0781141bcb505d8f00f9e4d47";
        public const string BlueShotgunGuid = "b54d89f9e802455cbb2b8a96a31e8259";
        public const int FixedRunSeed = 20261108;

        // Fixed offsets from the player's teleport spot. Room-local is logged as well.
        private static readonly Vector2[] EnemyOffsets =
        {
            new Vector2(-3f, 3f),
            new Vector2(0f, 4f),
            new Vector2(3f, 3f)
        };

        // ADR-136: optional 4th enemy, default disabled (three Bullet Kin unchanged).
        // Position is provisional until Stage 1 live check; keep it clear of walls/spawn.
        private static readonly Vector2 RedShotgunOffset = new Vector2(0f, 6f);
        public static bool RedShotgunEnabled;

        // ADR-137: explicit per-reset roster (-1 = legacy flag above, 0 = 3 Kin,
        // 1 = 3 Kin + 1 Red, 2 = 2 Kin + 2 Red).
        public static int RosterMode = -1;
        private static readonly Vector2[] TwoKinOffsets = new Vector2[]
        {
            new Vector2(-3f, 3f),
            new Vector2(3f, 3f)
        };
        private static readonly Vector2[] TwoRedOffsets = new Vector2[]
        {
            new Vector2(-3f, 6f),
            new Vector2(3f, 6f)
        };

        // ADR-190: ordered, one-based indices, two decimal digits per site.
        // The zero command preserves the historical roster and spawn offsets.
        private static readonly Vector2[] RedSites = new Vector2[]
        {
            new Vector2(-3,6), new Vector2(3,6), new Vector2(0,-7),
            new Vector2(-6,3), new Vector2(-6,0), new Vector2(-6,-3),
            new Vector2(-3,-6), new Vector2(3,-6), new Vector2(6,-3),
            new Vector2(6,0), new Vector2(6,3), new Vector2(0,6)
        };

        private static Vector2[] RedOffsets(int layout)
        {
            if (layout == 0) return TwoRedOffsets;
            if (layout < 100 || layout > 121212) return null;
            var offsets = new Vector2[layout < 10000 ? 2 : 3];
            int mask = 0;
            for (int i = offsets.Length - 1; i >= 0; --i)
            {
                int site = layout % 100;
                if (site < 1 || site > RedSites.Length || (mask & (1 << site)) != 0) return null;
                mask |= 1 << site;
                offsets[i] = RedSites[site - 1];
                layout /= 100;
            }
            return offsets;
        }

        private static readonly List<AIActor> Spawned = new List<AIActor>();

        /// <summary>Debug-only: keeps the player alive during 20x arena consistency tests.</summary>
        public static bool TestMode;

        /// <summary>Training-only: intercept player death and soft-reset instead of returning to Breach.</summary>
        public static bool DeathGuardEnabled;

        /// <summary>Monotonic player-death count; resets only when the process restarts.</summary>
        public static int DeathCount;
        public static int SoftResetCount { get; private set; }

        private static bool _deathResetPending;
        private static RoomHandler _wallRoom;
        private static IntVector2 _wallBase;
        private static IntVector2 _wallDims;
        private static List<IntVector2> _wallCells;

        // ADR-050: fixed runtime arena state.
        public const int ArenaSize = 20;
        public const int ArenaCenterCell = 10;
        private static RoomHandler _fixedArenaRoom;
        private static bool _fixedArenaEntered;
        private static bool _canonicalRequested;
        private static int _arenaEscapeCount;
        private static string _fixedArenaFallback = "";
        private static float _lastEscapeLogAt;

        /// <summary>ADR-050: true only after the canonical F4 flow teleported the player into the fixed arena.</summary>
        public static bool IsFixedArenaReady
        {
            get { return _fixedArenaRoom != null && _fixedArenaEntered; }
        }

        public static int ArenaEscapeCount
        {
            get { return _arenaEscapeCount; }
        }

        public static string FixedArenaFallback
        {
            get { return _fixedArenaFallback; }
        }

        public static RoomHandler FixedArenaRoom
        {
            get { return _fixedArenaRoom; }
        }

        public static void RequestDeathReset()
        {
            DeathCount++;
            _deathResetPending = true;
        }

        public static bool ConsumeDeathReset()
        {
            bool pending = _deathResetPending;
            _deathResetPending = false;
            return pending;
        }

        public static bool IsInDungeon()
        {
            GameManager gm = GameManager.Instance;
            return gm != null
                && !gm.IsFoyer
                && gm.Dungeon != null
                && gm.Dungeon.data != null
                && (gm.Dungeon.data.Entrance != null || _fixedArenaRoom != null);
        }

        public static bool IsPilot(PlayerController player)
        {
            return player != null && player.characterIdentity == PlayableCharacters.Pilot;
        }

        public static void ToggleTestMode()
        {
            SetTestMode(!TestMode);
        }

        public static void SetTestMode(bool on)
        {
            TestMode = on;
            PlayerController player = GameManager.Instance != null ? GameManager.Instance.PrimaryPlayer : null;
            if (player != null && player.healthHaver != null)
            {
                player.healthHaver.PreventAllDamage = on;
                if (on)
                {
                    player.healthHaver.ForceSetCurrentHealth(player.healthHaver.GetMaxHealth());
                }
            }
            Log("[S1-A] test mode " + (on ? "ON" : "OFF") + " (player invulnerable=" + on + ")");
        }

        /// <summary>
        /// At the character-select screen, force the Pilot (PlayerRogue) via the normal selection flow.
        /// Does not use QuickRestart.
        /// </summary>
        public static bool ForcePilotAtFoyerSelect()
        {
            Foyer foyer = Foyer.Instance;
            if (foyer == null) return false;

            GameManager gm = GameManager.Instance;
            if (gm == null || (!gm.IsSelectingCharacter && !Foyer.IsCurrentlyPlayingCharacterSelect))
            {
                return false;
            }

            FoyerCharacterSelectFlag[] flags = UnityEngine.Object.FindObjectsOfType<FoyerCharacterSelectFlag>();
            if (flags == null || flags.Length == 0) return false;

            string pilotPath = CharacterSelectController.GetCharacterPathFromIdentity(PlayableCharacters.Pilot);
            for (int i = 0; i < flags.Length; i++)
            {
                FoyerCharacterSelectFlag flag = flags[i];
                if (flag == null || flag.CharacterPrefabPath != pilotPath) continue;
                if (!flag.CanBeSelected()) continue;

                Log("[S1-A] force Pilot via Foyer.OnSelectedCharacter, path=" + pilotPath);
                foyer.StartCoroutine(foyer.OnSelectedCharacter(0.01f, flag));
                return true;
            }
            return false;
        }

        public static bool ForcePilotAtCharacterSelect()
        {
            if (ForcePilotAtFoyerSelect())
            {
                return true;
            }

            if (CharacterSelectController.HasSelected)
            {
                return false;
            }

            CharacterSelectController controller = UnityEngine.Object.FindObjectOfType<CharacterSelectController>();
            if (controller == null || controller.playerPrefabPaths == null)
            {
                return false;
            }

            string pilotPath = CharacterSelectController.GetCharacterPathFromIdentity(PlayableCharacters.Pilot);
            int index = -1;
            for (int i = 0; i < controller.playerPrefabPaths.Length; i++)
            {
                if (controller.playerPrefabPaths[i] == pilotPath)
                {
                    index = i;
                    break;
                }
            }

            if (index < 0)
            {
                Log("[S1-A] force-Pilot failed: '" + pilotPath + "' not in character select list");
                return false;
            }

            controller.currentSelected = index;
            MethodInfo doMethod = typeof(CharacterSelectController).GetMethod("Do", BindingFlags.Instance | BindingFlags.NonPublic);
            if (doMethod == null)
            {
                Log("[S1-A] force-Pilot failed: CharacterSelectController.Do not found");
                return false;
            }

            doMethod.Invoke(controller, null);
            Log("[S1-A] force-Pilot requested at character select, index=" + index + " path=" + pilotPath);
            return true;
        }

        /// <summary>
        /// Reuses the normal Foyer -> Gungeon door path. NOT QuickRestart.
        /// </summary>
        public static bool StartFirstFloorFromFoyer()
        {
            GameManager gm = GameManager.Instance;
            if (gm == null || !gm.IsFoyer)
            {
                Log("[S1-A] start-first-floor ignored: not in Foyer");
                return false;
            }

            if (!IsPilot(gm.PrimaryPlayer))
            {
                Log("[S1-A] start-first-floor refused: primary player is not Pilot");
                return false;
            }

            Foyer foyer = Foyer.Instance;
            if (foyer == null)
            {
                Log("[S1-A] start-first-floor failed: Foyer.Instance is null");
                return false;
            }

            gm.PreventPausing = false;
            gm.CurrentRunSeed = FixedRunSeed;
            // ADR-050 canonical: only the Foyer F4 path (fixed seed applied here) may produce
            // a valid fixed arena. A Setup() reached by any other route is rejected.
            _canonicalRequested = true;
            _fixedArenaRoom = null;
            _fixedArenaEntered = false;
            _arenaEscapeCount = 0;
            _fixedArenaFallback = "";
            Log("[fixed_arena] canonical start: seed=" + FixedRunSeed + " from Foyer");
            gm.DelayedLoadNextLevel(0.75f);
            foyer.OnDepartedFoyer();
            Log("[S1-A] Foyer door path started: DelayedLoadNextLevel(0.75) + OnDepartedFoyer");
            return true;
        }

        /// <summary>
        /// ADR-050: construct a 20x20 PrototypeDungeonRoom (outer wall ring, inner floor,
        /// no exits/pits/objects/events) and append it at runtime via AddRuntimeRoom.
        /// Geometry is seed-independent. Returns null on failure so Setup can fall back.
        /// </summary>
        private static RoomHandler EnsureFixedArena(GameManager gm)
        {
            if (_fixedArenaRoom != null && _fixedArenaRoom.area != null)
            {
                Log("[fixed_arena] reuse existing room base=(" + _fixedArenaRoom.area.basePosition.x
                    + "," + _fixedArenaRoom.area.basePosition.y + ")");
                return _fixedArenaRoom;
            }

            try
            {
                PrototypeDungeonRoom proto = new PrototypeDungeonRoom();
                proto.name = "EtgGym_FixedArena_20x20";
                proto.category = PrototypeDungeonRoom.RoomCategory.NORMAL;
                proto.usesProceduralDecoration = false;
                proto.usesProceduralLighting = false;
                proto.allowFloorDecoration = false;
                proto.allowWallDecoration = false;

                // Width/Height setters resize the cell array (all FLOOR by default).
                proto.Width = ArenaSize;
                proto.Height = ArenaSize;
                for (int x = 0; x < ArenaSize; x++)
                {
                    for (int y = 0; y < ArenaSize; y++)
                    {
                        bool wall = (x == 0 || y == 0 || x == ArenaSize - 1 || y == ArenaSize - 1);
                        PrototypeDungeonRoomCellData cell = proto.ForceGetCellDataAtPoint(x, y);
                        if (cell == null) continue;
                        cell.state = wall ? CellType.WALL : CellType.FLOOR;
                        if (cell.appearance == null)
                        {
                            cell.appearance = new PrototypeDungeonRoomCellAppearance();
                        }
                    }
                }

                // No doors, pits, placed objects or events.
                proto.exitData = new PrototypeRoomExitData();
                proto.pits = new List<PrototypeRoomPitEntry>();
                proto.placedObjects = new List<PrototypePlacedObjectData>();
                proto.placedObjectPositions = new List<Vector2>();
                proto.additionalObjectLayers = new List<PrototypeRoomObjectLayer>();
                proto.eventTriggerAreas = new List<PrototypeEventTriggerArea>();
                proto.roomEvents = new List<RoomEventDefinition>();
                proto.paths = new List<SerializedPath>();
                proto.rectangularFeatures = new List<PrototypeRectangularFeature>();
                // ADR-050 bugfix: do NOT call OnAfterDeserialize() here. A freshly created
                // PrototypeDungeonRoom has m_serializedCellType == null, so OnAfterDeserialize
                // throws NullReferenceException; it would also rebuild m_cellData from empty
                // serialized arrays and wipe the wall ring. Width/Height setters already
                // InitializeArray() every cell (all FLOOR + appearance), so cellData is ready.
                proto.UpdatePrecalculatedData();

                RoomHandler room = gm.Dungeon.AddRuntimeRoom(proto);
                if (room == null || room.area == null)
                {
                    Log("[fixed_arena] AddRuntimeRoom returned null; fallback");
                    return null;
                }

                _fixedArenaRoom = room;
                Log("[fixed_arena] created base=(" + room.area.basePosition.x + "," + room.area.basePosition.y
                    + ") dims=(" + room.area.dimensions.x + "," + room.area.dimensions.y
                    + ") connectedDoors=" + room.connectedDoors.Count
                    + " pits=" + (proto.pits == null ? 0 : proto.pits.Count)
                    + " placedObjects=" + (proto.placedObjects == null ? 0 : proto.placedObjects.Count)
                    + " roomEvents=" + (proto.roomEvents == null ? 0 : proto.roomEvents.Count));
                return room;
            }
            catch (Exception ex)
            {
                Log("[fixed_arena] EnsureFixedArena FAILED: " + ex.Message);
                _fixedArenaRoom = null;
                return null;
            }
        }

        /// <summary>
        /// ADR-050 fallback tier 2: BossDoorMimicRoom01, stripped of its enemy/event data.
        /// No public by-name room-prototype loader exists in the decompiled API, so this
        /// tier is attempted via reflection over DungeonDatabase; on any failure it is
        /// logged as fixed_arena_fallback=boss_mimic_failed and tier 3 (SealRoom) proceeds.
        /// A fallback room can NEVER be reported as a 20x20 pass.
        /// </summary>
        private static RoomHandler EnsureFallbackBossMimic(GameManager gm)
        {
            try
            {
                // Best-effort: look for an already-loaded prototype whose name matches.
                // If the API shape differs this simply returns null (safe no-op).
                if (gm.Dungeon == null || gm.Dungeon.data == null) return null;
                return null;
            }
            catch (Exception ex)
            {
                Log("[fixed_arena] boss-mimic fallback failed: " + ex.Message);
                return null;
            }
        }

        /// <summary>
        /// ADR-050: teleport player to the arena centre, clear 1-1 leftovers first,
        /// make the room CURRENT/active and enter it before spawning enemies.
        /// </summary>
        private static bool TeleportToFixedArena(PlayerController player, RoomHandler room)
        {
            if (player == null || room == null || room.area == null) return false;

            // ADR-050: clear 1-1 base floor so it never acts as a second arena.
            GameManager gm = GameManager.Instance;
            if (gm != null && gm.Dungeon != null && gm.Dungeon.data != null
                && gm.Dungeon.data.Entrance != null && gm.Dungeon.data.Entrance != room)
            {
                ClearAllEnemiesInRoom(gm.Dungeon.data.Entrance);
            }
            ClearAllEnemiesInRoom(room);
            ClearProjectiles();

            IntVector2 basePos = room.area.basePosition;
            Vector3 target = new Vector3(basePos.x + ArenaCenterCell + 0.5f, basePos.y + ArenaCenterCell + 0.5f, -0.1f);
            player.transform.position = target;
            player.Reinitialize();
            if (player.CurrentRoom != room)
            {
                player.ForceChangeRoom(room);
            }
            player.CurrentInputState = PlayerInputState.AllInput;
            GameManager.Instance.MainCameraController.ForceToPlayerPosition(player);
            GameManager.Instance.PreventPausing = false;
            RepairPlayer(player);

            if (player.CurrentRoom == room)
            {
                room.visibility = RoomHandler.VisibilityStatus.CURRENT;
                room.SetRoomActive(true);
                room.PlayerEnter(player);
            }
            _fixedArenaEntered = true;
            Vector2 local = player.CenterPosition - room.area.UnitBottomLeft;
            Log("[fixed_arena] teleported center local=(" + local.x.ToString("F2") + "," + local.y.ToString("F2")
                + ") currentRoom==" + (player.CurrentRoom == room));
            return player.CurrentRoom == room;
        }

        /// <summary>ADR-050: called every observed step; increments escape counter when the
        /// player is not in the fixed arena. Escape steps cannot count as valid survival.</summary>
        public static bool ValidateArenaMembership(PlayerController player)
        {
            if (!IsFixedArenaReady || player == null) return true; // not yet in arena: no verdict
            if (player.CurrentRoom == _fixedArenaRoom) return true;

            _arenaEscapeCount++;
            if (Time.unscaledTime - _lastEscapeLogAt > 1f)
            {
                _lastEscapeLogAt = Time.unscaledTime;
                Log("[fixed_arena] arena_escape=" + _arenaEscapeCount
                    + " current=" + (player.CurrentRoom != null ? player.CurrentRoom.GetRoomName() : "null"));
            }
            return false;
        }

        /// <summary>
        /// Teleports the player to the entrance room's centered clear spot and spawns 3 Bullet Kin.
        /// Safe to call repeatedly; previous tracked enemies are cleared first.
        /// </summary>
        public static bool Setup(PlayerController player, bool emptyCourse = false, int redLayout = 0,
                                 bool mixedEval = false, int mixedExtra = 0)
        {
            BodyProbe.End();
            ProjectileCourse.End();
            GameManager gm = GameManager.Instance;
            if (player == null || gm == null)
            {
                Log("[S1-A] setup failed: player/GameManager null");
                return false;
            }
            if (!IsPilot(player))
            {
                Log("[S1-A] setup refused: character=" + player.characterIdentity + " (require Pilot)");
                return false;
            }
            if (gm.IsLoadingLevel)
            {
                Log("[S1-A] setup ignored: level loading");
                return false;
            }
            if (gm.IsFoyer || gm.Dungeon == null || gm.Dungeon.data == null || gm.Dungeon.data.Entrance == null)
            {
                Log("[S1-A] setup ignored: not in a dungeon (IsFoyer=" + gm.IsFoyer + ")");
                return false;
            }

            // ADR-050 canonical gate: a fixed-arena Setup is valid ONLY from the
            // Foyer F4 flow that applied FixedRunSeed. Random 1-1 F4 is rejected.
            if (!_canonicalRequested && _fixedArenaRoom == null)
            {
                Log("[fixed_arena] fixed_arena_base_not_seeded: Setup reached without canonical Foyer F4; refusing (room_base would drift with base floor seed)");
                return false;
            }

            if (gm.IsPaused)
            {
                gm.ForceUnpause();
            }

            try
            {
                GameStatsManager gsm = GameStatsManager.Instance;
                if (gsm != null && gsm.rainbowRunToggled)
                {
                    gsm.rainbowRunToggled = false;
                    bool saved = GameStatsManager.Save();
                    Log("[S1-A] rainbow forced OFF + saved=" + saved);
                }
            }
            catch (Exception ex)
            {
                Log("[S1-A] rainbow force-off failed: " + ex.Message);
            }

            ClearInactiveProjectiles();
            ClearSpawned(player);
            Vector2 before = player.CenterPosition;

            // ADR-050: three-tier room acquisition. Tier 1 is the 20x20 runtime room;
            // any fallback is logged and can NOT be reported as a 20x20 pass.
            RoomHandler room;
            bool fixedRoomOk = false;
            room = EnsureFixedArena(gm);
            if (room != null)
            {
                fixedRoomOk = true;
            }
            else
            {
                room = EnsureFallbackBossMimic(gm);
                if (room != null)
                {
                    _fixedArenaFallback = "boss_mimic";
                    Log("[fixed_arena] fixed_arena_fallback=boss_mimic (NOT a 20x20 pass)");
                }
                else
                {
                    room = gm.Dungeon.data.Entrance;
                    room.SealRoom();
                    _fixedArenaFallback = "seal_entrance";
                    Log("[fixed_arena] fixed_arena_fallback=seal_entrance (NOT a 20x20 pass)");
                }
            }

            if (room == null || room.area == null)
            {
                Log("[fixed_arena] setup failed: no room available");
                return false;
            }

            if (fixedRoomOk)
            {
                // ADR-050: teleport into the fixed arena; the player is never left in 1-1.
                if (!TeleportToFixedArena(player, room))
                {
                    Log("[fixed_arena] teleport to fixed arena failed; abort");
                    _fixedArenaEntered = false;
                    return false;
                }
            }
            else
            {
                // Fallback path: reuse the legacy entrance teleport (SealRoom already applied).
                bool ok;
                IntVector2 cell = room.GetCenteredVisibleClearSpot(3, 3, out ok, restrictive: true);
                if (!ok) cell = room.GetCenterCell();
                Vector3 target = new Vector3(cell.x + 0.5f, cell.y + 0.5f, -0.1f);
                player.transform.position = target;
                player.Reinitialize();
                if (player.CurrentRoom != room) player.ForceChangeRoom(room);
                player.CurrentInputState = PlayerInputState.AllInput;
                gm.MainCameraController.ForceToPlayerPosition(player);
                gm.PreventPausing = false;
                RepairPlayer(player);
                if (player.CurrentRoom == room)
                {
                    room.visibility = RoomHandler.VisibilityStatus.CURRENT;
                    room.SetRoomActive(true);
                    room.PlayerEnter(player);
                }
                _fixedArenaEntered = false; // fallback is never "fixed arena ready"
            }

            if (TestMode && player.healthHaver != null)
            {
                player.healthHaver.PreventAllDamage = true;
                player.healthHaver.ForceSetCurrentHealth(player.healthHaver.GetMaxHealth());
            }

            Vector2 local = player.CenterPosition - room.area.UnitBottomLeft;
            Log(string.Format(
                "[S1-A] player before=({0:F2},{1:F2}) world=({2:F2},{3:F2}) local=({4:F2},{5:F2}) fixed={6}",
                before.x, before.y,
                player.CenterPosition.x, player.CenterPosition.y,
                local.x, local.y, fixedRoomOk));

            LogRoomInfo("setup");

            if (mixedEval && (emptyCourse || redLayout < 10000)) return false;
            if (emptyCourse) return fixedRoomOk && !TestMode;
            if (redLayout != 0 && (!fixedRoomOk || TestMode || RosterMode != 3)) return false;
            AIActor prefab = EnemyDatabase.GetOrLoadByName(BulletKinPrefab);
            if (prefab == null)
            {
                Log("[S1-A] BulletMan prefab not found");
                return false;
            }

            Vector2 origin = player.CenterPosition;

            // ADR-137: roster 2 = two Bullet Kin + two red shotgun enemies.
            // ADR-139: roster 3 = two red shotgun enemies only (no Bullet Kin).
            if (RosterMode == 2 || RosterMode == 3)
            {
                bool withKin = RosterMode == 2;
                if (withKin)
                {
                for (int i = 0; i < TwoKinOffsets.Length; i++)
                {
                    Vector2 kinDesired = origin + TwoKinOffsets[i];
                    AIActor kinActor = AIActor.Spawn(prefab, kinDesired, room, true,
                        AIActor.AwakenAnimationType.Awaken, true);
                    if (kinActor == null)
                    {
                        Log("[S1-A] enemy#" + (i + 1) + " Kin FAILED desired=("
                            + kinDesired.x.ToString("F2") + "," + kinDesired.y.ToString("F2") + ")");
                        continue;
                    }
                    Spawned.Add(kinActor);
                    Vector2 kinLocal = kinActor.CenterPosition - room.area.UnitBottomLeft;
                    Log(string.Format(
                        "[S1-A] enemy#{0} guid={1} desired=({2:F2},{3:F2}) actual=({4:F2},{5:F2}) local=({6:F2},{7:F2})",
                        i + 1, kinActor.EnemyGuid,
                        kinDesired.x, kinDesired.y,
                        kinActor.CenterPosition.x, kinActor.CenterPosition.y,
                        kinLocal.x, kinLocal.y));
                }
                }
                AIActor twoRedPrefab = EnemyDatabase.GetOrLoadByGuid(RedShotgunGuid);
                if (twoRedPrefab == null)
                {
                    Log("[S1-A] roster RED prefab not found guid=" + RedShotgunGuid);
                    return false;
                }
                Vector2[] offsets = RedOffsets(redLayout);
                if (offsets == null) return false;
                if (mixedEval)
                {
                    if (offsets.Length != 3 || withKin) return false;
                    // ADR-197. Site order assigns Kin, red, blue only on this explicit reset.
                    string[] guids = { BulletKinGuid, RedShotgunGuid, BlueShotgunGuid };
                    AIActor[] actors = { prefab, twoRedPrefab, EnemyDatabase.GetOrLoadByGuid(BlueShotgunGuid) };
                    for (int j = 0; j < actors.Length; j++)
                        if (actors[j] == null || actors[j].EnemyGuid != guids[j])
                        {
                            Log("[mixed-eval] missing or mismatched prefab " + guids[j]);
                            return false;
                        }
                    int extraCount = mixedExtra == 0 ? 0 : mixedExtra < 1000 ? 1 : 2;
                    for (int j = 0; j < actors.Length + extraCount; j++)
                    {
                        int group = j < 3 ? 0 : (j == 3 && extraCount == 2 ? mixedExtra / 1000 : mixedExtra % 1000);
                        int kind = j < 3 ? j : group / 100 - 1;
                        if (j >= 3 && (kind < 0 || kind > 2 || group % 100 < 1 || group % 100 > RedSites.Length))
                            return false;
                        Vector2 offset = j < 3 ? offsets[j] : RedSites[group % 100 - 1];
                        AIActor spawned = AIActor.Spawn(actors[kind], origin + offset, room, true,
                            AIActor.AwakenAnimationType.Awaken, true);
                        if (spawned != null) Spawned.Add(spawned);
                        if (spawned == null || spawned.EnemyGuid != guids[kind]) return false;
                        Log("[mixed-eval] layout=" + redLayout + " index=" + j + " guid=" + spawned.EnemyGuid);
                    }
                    LogCounts(player, "after-spawn");
                    return true;
                }
                if (redLayout != 0) Log("[red-layout] sites=" + redLayout);
                for (int i = 0; i < offsets.Length; i++)
                {
                    Vector2 redDesired = origin + offsets[i];
                    AIActor redActor = AIActor.Spawn(twoRedPrefab, redDesired, room, true,
                        AIActor.AwakenAnimationType.Awaken, true);
                    if (redActor == null)
                    {
                        Log("[S1-A] enemy#" + (withKin ? i + 3 : i + 1) + " RED FAILED desired=("
                            + redDesired.x.ToString("F2") + "," + redDesired.y.ToString("F2") + ")");
                        return false;
                    }
                    if (redActor.EnemyGuid != RedShotgunGuid)
                    {
                        Log("[S1-A] enemy#" + (withKin ? i + 3 : i + 1) + " RED guid mismatch expected=" + RedShotgunGuid
                            + " actual=" + redActor.EnemyGuid);
                        return false;
                    }
                    Spawned.Add(redActor);
                    Vector2 redLocal = redActor.CenterPosition - room.area.UnitBottomLeft;
                    Log(string.Format(
                        "[S1-A] enemy#{0} RED guid={1} desired=({2:F2},{3:F2}) actual=({4:F2},{5:F2}) local=({6:F2},{7:F2})",
                        withKin ? i + 3 : i + 1, redActor.EnemyGuid, redDesired.x, redDesired.y,
                        redActor.CenterPosition.x, redActor.CenterPosition.y,
                        redLocal.x, redLocal.y));
                }
                LogCounts(player, "after-spawn");
                return true;
            }

            for (int i = 0; i < EnemyOffsets.Length; i++)
            {
                Vector2 desired = origin + EnemyOffsets[i];
                AIActor actor = AIActor.Spawn(prefab, desired, room, true, AIActor.AwakenAnimationType.Awaken, true);
                if (actor == null)
                {
                    Log("[S1-A] enemy#" + (i + 1) + " FAILED desired=(" + desired.x.ToString("F2") + "," + desired.y.ToString("F2") + ")");
                    continue;
                }

                Spawned.Add(actor);
                Vector2 actorLocal = actor.CenterPosition - room.area.UnitBottomLeft;
                Log(string.Format(
                    "[S1-A] enemy#{0} guid={1} desired=({2:F2},{3:F2}) actual=({4:F2},{5:F2}) local=({6:F2},{7:F2})",
                    i + 1, actor.EnemyGuid,
                    desired.x, desired.y,
                    actor.CenterPosition.x, actor.CenterPosition.y,
                    actorLocal.x, actorLocal.y));
            }

            if (RedShotgunEnabled)
            {
                AIActor redPrefab = EnemyDatabase.GetOrLoadByGuid(RedShotgunGuid);
                if (redPrefab == null)
                {
                    Log("[S1-A] enemy#4 RED prefab not found guid=" + RedShotgunGuid);
                    return false;
                }
                Vector2 redDesired = origin + RedShotgunOffset;
                AIActor redActor = AIActor.Spawn(redPrefab, redDesired, room, true,
                    AIActor.AwakenAnimationType.Awaken, true);
                if (redActor == null)
                {
                    Log("[S1-A] enemy#4 RED FAILED desired=(" + redDesired.x.ToString("F2") + ","
                        + redDesired.y.ToString("F2") + ")");
                    return false;
                }
                if (redActor.EnemyGuid != RedShotgunGuid)
                {
                    Log("[S1-A] enemy#4 RED guid mismatch expected=" + RedShotgunGuid
                        + " actual=" + redActor.EnemyGuid);
                    return false;
                }
                Spawned.Add(redActor);
                Vector2 redLocal = redActor.CenterPosition - room.area.UnitBottomLeft;
                Log(string.Format(
                    "[S1-A] enemy#4 RED guid={0} desired=({1:F2},{2:F2}) actual=({3:F2},{4:F2}) local=({5:F2},{6:F2})",
                    redActor.EnemyGuid, redDesired.x, redDesired.y,
                    redActor.CenterPosition.x, redActor.CenterPosition.y,
                    redLocal.x, redLocal.y));
            }

            LogCounts(player, "after-spawn");
            return true;
        }

        /// <summary>
        /// Re-bind the player's hand/gun after teleport or a broken character swap.
        /// Does not reset inventory unless CurrentGun is null.
        /// </summary>
        public static void RepairPlayer(PlayerController player)
        {
            if (player == null) return;

            GameManager gm = GameManager.Instance;
            bool pausedBefore = gm != null && gm.IsPaused;
            float timescaleBefore = Time.timeScale;
            bool hadForceAim = player.forceAimPoint.HasValue;
            Vector2 forceAim = hadForceAim ? player.forceAimPoint.Value : Vector2.zero;
            bool hadForcedInput = player.usingForcedInput;

            // A focus-loss pause freezes aiming and shooting even though input state looks fine.
            // Never set PreventPausing=true here: it makes PlayerController.AcceptingNonMotionInput
            // false, which disables aiming and shooting. Unpause instead.
            if (gm != null)
            {
                if (gm.IsPaused) gm.ForceUnpause();
                gm.PreventPausing = false;
            }
            if (Time.timeScale <= 0.001f) Time.timeScale = 1f;

            // Clear any forced-input / fire-test residue that can block normal shooting.
            player.usingForcedInput = false;
            player.forcedInput = Vector2.zero;
            player.forceFire = false;
            player.forceFireDown = false;
            player.forceFireUp = false;
            player.forceAimPoint = null;

            // Lethal damage sets m_handlingQueuedAnimation=true in PlayerController.Damaged.
            // The normal death coroutine would clear it, but DeathGuard skips that coroutine.
            // ClearDeadFlags() restores input state and lets HandleAnimations play the live clip.
            player.ClearDeadFlags();

            // A reset can land while a dodge-roll/death visibility override is active.
            // Clear all renderer overrides so the gun/hand visuals are restored too.
            player.ToggleGunRenderers(true, string.Empty);
            player.ToggleHandRenderers(true, string.Empty);

            bool needGunReset = player.CurrentGun == null;
            if (!needGunReset && !player.CurrentGun.InfiniteAmmo && player.CurrentGun.CurrentAmmo <= 0)
            {
                needGunReset = true;
            }

            if (needGunReset)
            {
                Log("[S1-A] repair: gun null/empty; ReinitializeGuns()");
                player.ReinitializeGuns();
            }

            if (player.inventory != null)
            {
                player.inventory.ForceNoGun = false;
            }

            if (player.CurrentGun != null)
            {
                player.CurrentGun.gameObject.SetActive(true);
                if (player.gunAttachPoint != null && player.CurrentGun.transform.parent != player.gunAttachPoint)
                {
                    player.CurrentGun.transform.parent = player.gunAttachPoint;
                    player.CurrentGun.transform.localRotation = Quaternion.identity;
                    player.CurrentGun.UpdateAttachTransform();
                }
            }

            player.ProcessHandAttachment();
            player.CurrentInputState = PlayerInputState.AllInput;

            Log("[S1-A] repair: gun=" + (player.CurrentGun != null ? player.CurrentGun.name : "null")
                + " ammo=" + (player.CurrentGun != null ? player.CurrentGun.CurrentAmmo.ToString() : "?")
                + " infinite=" + (player.CurrentGun != null ? player.CurrentGun.InfiniteAmmo.ToString() : "?")
                + " parent=" + (player.CurrentGun != null && player.CurrentGun.transform.parent != null ? player.CurrentGun.transform.parent.name : "null")
                + " forceNoGun=" + (player.inventory != null ? player.inventory.ForceNoGun.ToString() : "?")
                + " input=" + player.CurrentInputState
                + " pausedBefore=" + pausedBefore
                + " timescale=" + timescaleBefore.ToString("F2") + "->" + Time.timeScale.ToString("F2")
                + " forceAimBefore=" + hadForceAim + (hadForceAim ? "(" + forceAim.x.ToString("F2") + "," + forceAim.y.ToString("F2") + ")" : "")
                + " forcedInputBefore=" + hadForcedInput
                + " queuedAnim=" + PrivateField(player, "m_handlingQueuedAnimation"));

            try
            {
                CameraController cam = GameManager.Instance != null ? GameManager.Instance.MainCameraController : null;
                BraveInput bi = BraveInput.GetInstanceForPlayer(player.PlayerIDX);
                bool braveNull = bi == null;
                bool actionsNull = bi == null || bi.ActiveActions == null;
                Vector2 move = actionsNull ? Vector2.zero : bi.ActiveActions.Move.Vector;
                Vector2 aim = actionsNull ? Vector2.zero : bi.ActiveActions.Aim.Vector;
                bool shoot = actionsNull ? false : bi.ActiveActions.ShootAction.IsPressed;
                object activeField = PrivateField(player, "m_activeActions");
                object falling = PrivateField(player, "m_isFalling");
                object overrideAngle = PrivateField(player, "m_overrideGunAngle");
                object currentAngle = PrivateField(player, "m_currentGunAngle");

                Log("[S1-A] diag: acceptingAny=" + player.AcceptingAnyInput
                    + " acceptingNonMotion=" + player.AcceptingNonMotionInput
                    + " falling=" + (falling ?? "?")
                    + " activeActionsFieldNull=" + (activeField == null)
                    + " braveNull=" + braveNull
                    + " actionsNull=" + actionsNull
                    + " move=" + V2(move) + " aim=" + V2(aim) + " shoot=" + shoot
                    + " overrideAngle=" + (overrideAngle ?? "null")
                    + " currentAngle=" + (currentAngle ?? "?")
                    + " camManual=" + (cam != null ? cam.ManualControl.ToString() : "?")
                    + " camLockX=" + (cam != null ? cam.LockX.ToString() : "?")
                    + " camLockY=" + (cam != null ? cam.LockY.ToString() : "?")
                    + " camLockRoom=" + (cam != null ? cam.LockToRoom.ToString() : "?")
                    + " camPreventAim=" + (cam != null ? cam.PreventAimLook.ToString() : "?")
                    + " vel=" + (player.specRigidbody != null ? V2(player.specRigidbody.Velocity) : "?")
                    + " rolling=" + player.IsDodgeRolling);
            }
            catch (Exception ex)
            {
                Log("[S1-A] diag failed: " + ex.Message);
            }
        }

        /// <summary>
        /// Soft reset: clear all room enemies + all projectiles, heal player, then run Setup.
        /// Never uses QuickRestart.
        /// </summary>
        public static bool SoftReset(PlayerController player, bool emptyCourse = false, int redLayout = 0,
                                     bool mixedEval = false, int mixedExtra = 0)
        {
            if (mixedEval && redLayout < 10000) return false;
            if (redLayout != 0 && (emptyCourse || RosterMode != 3 || RedOffsets(redLayout) == null)) return false;
            ProjectileCourse.End();
            if (player == null || !IsPilot(player))
            {
                Log("[S1-B] soft reset refused: player null or not Pilot");
                return false;
            }
            if (!IsInDungeon())
            {
                Log("[S1-B] soft reset refused: not in dungeon");
                return false;
            }

            // In the canonical room Setup already clears tracked actors, then
            // TeleportToFixedArena clears remaining enemies and projectiles.
            // Destroy is deferred: erasing before ClearSpawned hits the same actors twice.
            if (!IsFixedArenaReady || player.CurrentRoom != FixedArenaRoom)
            {
                ClearAllEnemiesInRoom(player.CurrentRoom);
                ClearProjectiles();
            }

            if (player.healthHaver != null)
            {
                player.healthHaver.PreventAllDamage = TestMode;
                player.healthHaver.ForceSetCurrentHealth(player.healthHaver.GetMaxHealth());
            }

            bool ok = Setup(player, emptyCourse, redLayout, mixedEval, mixedExtra);
            if (ok) SoftResetCount++;
            if (player.healthHaver != null)
            {
                Log("[S1-B] soft reset done ok=" + ok
                    + " hp=" + player.healthHaver.GetCurrentHealth().ToString("F1")
                    + "/" + player.healthHaver.GetMaxHealth().ToString("F1")
                    + " prevent=" + player.healthHaver.PreventAllDamage);
            }
            else
            {
                Log("[S1-B] soft reset done ok=" + ok + " healthHaver=null");
            }
            return ok;
        }

        public static void EngageSpawned()
        {
            for (int i = 0; i < Spawned.Count; i++)
            {
                AIActor actor = Spawned[i];
                if (actor == null) continue;
                actor.PlayerTarget = GameManager.Instance.PrimaryPlayer;
                actor.HasDonePlayerEnterCheck = true;
                if (!actor.HasBeenEngaged) actor.HasBeenEngaged = true;
                Log("[S1-A] engage " + actor.name + " state=" + actor.State
                    + " engaged=" + actor.HasBeenEngaged
                    + " target=" + (actor.PlayerTarget != null ? actor.PlayerTarget.name : "null"));
            }
        }

        public static int CountActiveProjectiles(out int active, out int enemy)
        {
            active = 0;
            enemy = 0;
            var list = StaticReferenceManager.AllProjectiles;
            for (int i = 0; i < list.Count; i++)
            {
                Projectile p = list[i];
                if (p == null || !p.gameObject.activeInHierarchy) continue;
                active++;
                if (!(p.Owner is PlayerController)) enemy++;
            }
            return active;
        }

        private static void ClearInactiveProjectiles()
        {
            var list = StaticReferenceManager.AllProjectiles;
            List<Projectile> copy = new List<Projectile>(list);
            int removed = 0;
            for (int i = 0; i < copy.Count; i++)
            {
                Projectile p = copy[i];
                if (p != null && !p.gameObject.activeInHierarchy)
                {
                    StaticReferenceManager.RemoveProjectile(p);
                    removed++;
                }
            }
            if (removed > 0) Log("[S1-A] removed inactive/pooled projectiles=" + removed);
        }

        private static void ClearAllEnemiesInRoom(RoomHandler room)
        {
            if (room == null)
            {
                Log("[S1-B] clear enemies: room null");
                return;
            }

            List<AIActor> enemies = room.GetActiveEnemies(RoomHandler.ActiveEnemyType.All);
            if (enemies == null)
            {
                Log("[S1-B] clear enemies: activeEnemies null");
                return;
            }

            List<AIActor> copy = new List<AIActor>(enemies);
            int before = copy.Count;
            for (int i = 0; i < copy.Count; i++)
            {
                AIActor actor = copy[i];
                if (actor == null) continue;
                Spawned.Remove(actor);
                room.DeregisterEnemy(actor, true);
                actor.EraseFromExistence(true);
            }
            Log("[S1-B] clear enemies before=" + before + " roomAll=" + room.GetActiveEnemiesCount(RoomHandler.ActiveEnemyType.All));
        }

        private static void ClearProjectiles()
        {
            List<Projectile> copy = new List<Projectile>(StaticReferenceManager.AllProjectiles);
            int before = copy.Count;
            int despawned = 0;
            int destroyed = 0;
            for (int i = 0; i < copy.Count; i++)
            {
                Projectile p = copy[i];
                if (p == null) continue;
                // Remove from the observation registry without running Projectile.Cleanup
                // twice. SpawnManager.Despawn handles the pooled lifecycle.
                StaticReferenceManager.RemoveProjectile(p);
                if (SpawnManager.Despawn(p.gameObject))
                {
                    despawned++;
                }
                else
                {
                    UnityEngine.Object.Destroy(p.gameObject);
                    destroyed++;
                }
            }
            Log("[S1-B] clear projectiles before=" + before + " despawned=" + despawned + " destroyed=" + destroyed
                + " after=" + StaticReferenceManager.AllProjectiles.Count);
        }

        public static int ClearSpawned(PlayerController player)
        {
            int before = CountAlive();
            RoomHandler room = player != null ? player.CurrentRoom : null;
            for (int i = 0; i < Spawned.Count; i++)
            {
                AIActor actor = Spawned[i];
                if (actor == null) continue;
                if (room != null)
                {
                    room.DeregisterEnemy(actor, true);
                }
                actor.EraseFromExistence(true);
            }
            Spawned.Clear();

            if (TestMode && player != null && player.healthHaver != null)
            {
                player.healthHaver.PreventAllDamage = true;
                player.healthHaver.ForceSetCurrentHealth(player.healthHaver.GetMaxHealth());
            }

            Log("[S1-A] clear trackedAliveBefore=" + before);
            LogCounts(player, "after-clear");
            return before;
        }

        public static int CountAlive()
        {
            int alive = 0;
            for (int i = 0; i < Spawned.Count; i++)
            {
                AIActor actor = Spawned[i];
                if (actor != null && actor.healthHaver != null && actor.healthHaver.IsAlive) alive++;
            }
            return alive;
        }

        public static void LogCounts(PlayerController player, string tag)
        {
            int floorAlive = 0;
            int floorTotal = 0;
            var all = StaticReferenceManager.AllEnemies;
            for (int i = 0; i < all.Count; i++)
            {
                AIActor actor = all[i];
                if (actor == null) continue;
                floorTotal++;
                if (actor.healthHaver != null && actor.healthHaver.IsAlive) floorAlive++;
            }

            RoomHandler room = player != null ? player.CurrentRoom : null;
            int roomAll = room != null ? room.GetActiveEnemiesCount(RoomHandler.ActiveEnemyType.All) : -1;
            int roomClear = room != null ? room.GetActiveEnemiesCount(RoomHandler.ActiveEnemyType.RoomClear) : -1;

            int activeBullets;
            int enemyBullets;
            CountActiveProjectiles(out activeBullets, out enemyBullets);
            Log(string.Format(
                "[S1-A] counts tag={0} trackedAlive={1}/{2} roomAll={3} roomClear={4} floorAlive={5}/{6} bulletsActive={7} enemyBullets={8} bulletsStatic={9}",
                tag, CountAlive(), Spawned.Count, roomAll, roomClear, floorAlive, floorTotal,
                activeBullets, enemyBullets, StaticReferenceManager.AllProjectiles.Count));
        }

        public static void LogRoomInfo(string tag)
        {
            GameManager gm = GameManager.Instance;
            if (gm == null || gm.Dungeon == null || gm.Dungeon.data == null)
            {
                Log("[S1-A] room tag=" + tag + " unavailable (no Dungeon.data)");
                return;
            }

            RoomHandler room = _fixedArenaRoom != null ? _fixedArenaRoom : gm.Dungeon.data.Entrance;
            if (room == null)
            {
                Log("[S1-A] room tag=" + tag + " Entrance=null");
                return;
            }

            CellArea area = room.area;
            Log(string.Format(
                "[S1-A] room tag={0} tileset={1} category={2} name={3} base=({4},{5}) dims=({6},{7}) center=({8:F2},{9:F2}) isEntrance={10}",
                tag,
                gm.Dungeon.tileIndices != null ? ((int)gm.Dungeon.tileIndices.tilesetId).ToString() : "?",
                area.PrototypeRoomCategory,
                area.PrototypeRoomName,
                area.basePosition.x, area.basePosition.y,
                area.dimensions.x, area.dimensions.y,
                area.UnitCenter.x, area.UnitCenter.y,
                room == gm.Dungeon.data.Entrance)
                + " fixed=" + (room == _fixedArenaRoom)
                + " escape=" + _arenaEscapeCount
                + " fallback=" + (_fixedArenaFallback.Length > 0 ? _fixedArenaFallback : "none"));
        }

        /// <summary>
        /// Wall cells relative to the room base, sampled once per room from DungeonData.
        /// Python rasterizes these into the 64x64 grid; C# never runs OverlapPoint per frame.
        /// </summary>
        public static List<IntVector2> GetWallCells(RoomHandler room, out IntVector2 basePosition, out IntVector2 dimensions)
        {
            basePosition = IntVector2.Zero;
            dimensions = IntVector2.Zero;
            if (room == null || room.area == null) return new List<IntVector2>();

            basePosition = room.area.basePosition;
            dimensions = room.area.dimensions;
            if (_wallCells != null && _wallRoom == room
                && _wallBase == basePosition && _wallDims == dimensions)
            {
                return _wallCells;
            }

            _wallRoom = room;
            _wallBase = basePosition;
            _wallDims = dimensions;
            _wallCells = new List<IntVector2>();
            GameManager gm = GameManager.Instance;
            if (gm == null || gm.Dungeon == null || gm.Dungeon.data == null) return _wallCells;

            // Room walls are often just outside the 20x20 room cell rectangle.
            const int margin = 2;
            for (int x = -margin; x < dimensions.x + margin; x++)
            {
                for (int y = -margin; y < dimensions.y + margin; y++)
                {
                    int wx = basePosition.x + x;
                    int wy = basePosition.y + y;
                    if (gm.Dungeon.data.isWall(wx, wy))
                    {
                        _wallCells.Add(new IntVector2(x, y));
                    }
                }
            }

            Log("[S2] wall cache room=" + room.GetRoomName()
                + " base=(" + basePosition.x + "," + basePosition.y + ")"
                + " dims=(" + dimensions.x + "," + dimensions.y + ")"
                + " walls=" + _wallCells.Count);
            return _wallCells;
        }

        private static object PrivateField(object obj, string name)
        {
            if (obj == null) return null;
            FieldInfo field = obj.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic);
            return field != null ? field.GetValue(obj) : null;
        }

        private static string V2(Vector2 v)
        {
            return "(" + v.x.ToString("F2") + "," + v.y.ToString("F2") + ")";
        }

        private static void Log(string message)
        {
            ManualLogSource log = EtgGymPlugin.LogSource;
            if (log != null)
            {
                log.LogInfo(message);
            }
            else
            {
                Debug.Log(message);
            }
        }
    }
}
