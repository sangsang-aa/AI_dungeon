using System;
using System.Collections.Generic;
using System.Text;
using EtgGym.Arena;
using UnityEngine;

namespace EtgGym
{
    // ADR-179/181: one explicit volley. ADR-191 opts into timed waves only on three-red reset.
    internal static class ProjectileCourse
    {
        private static PlayerController _player;
        private static ProjectileTrapController _source;
        private const int Width = 27;
        private static readonly List<Projectile> Shots = new List<Projectile>();
        private static readonly List<int> Ids = new List<int>();
        private static readonly List<int> Hits = new List<int>(), Crossings = new List<int>();
        private static int _frame;
        private static string _cleanup = "null";
        internal static bool Wall { get; private set; }
        private static Vector2 _target;
        private static int _episode, _fireSeq;
        private static bool _failed;
        internal static bool Active { get; private set; }
        internal static bool Timed { get; private set; }
        private static float _start;
        private static int _slot, _skipped;
        private static int _sides, _side, _maxSlots;

        internal static bool BeginTimed(PlayerController player, int resetSeq, float now, int sides = 0,
                                        bool repeat = false)
        {
            if (!Begin(player, resetSeq, true)) return false;
            Timed = true;
            _sides = sides;
            _maxSlots = repeat ? 360 : 6;
            _start = now;
            _slot = _skipped = 0;
            return true;
        }

        internal static void Tick(int seq, float now)
        {
            if (!Timed || !Active || _failed || _slot >= _maxSlots || seq <= _episode
                || now - _start < 5f + 10f * _slot) return;
            _slot++;
            if (_fireSeq != 0)
            {
                ClearShots(false);
                Hits.Clear();
                Crossings.Clear();
                _fireSeq = _frame = 0;
            }
            if (_player == null || _player.specRigidbody == null
                || _player.specRigidbody.HitboxPixelCollider == null)
            {
                _failed = true;
                return;
            }
            // Clockwise source sides from the top. Consume the slot even if unsafe.
            if (_sides != 0)
            {
                int code = _sides;
                for (int i = (_slot - 1) % 6 + 1; i < 6; i++) code /= 10;
                _side = code % 10;
            }
            Vector3 line = Origin();
            Vector2 p = _player.specRigidbody.HitboxPixelCollider.UnitCenter;
            float gap = _side == 2 ? line.x - p.x : _side == 3 ? p.y - line.y
                      : _side == 4 ? p.x - line.x : line.y - p.y;
            if (gap < 4f)
            {
                _skipped++;
                return;
            }
            Fire(seq, true);
        }

        private static Vector3 Origin()
        {
            // Fixed start (11.25,11.125). Mirror lines around the playable bounds.
            Vector3 pos = _target;
            if (_side == 2 || _side == 4)
            {
                pos.x += _side == 2 ? 6f : -8.5f;
                pos.y -= .375f;
            }
            else pos.y += _side == 3 ? -6.75f : 6f;
            return pos;
        }

        internal static bool Owns(Projectile p)
        {
            return Active && p != null && _source != null && p.TrapOwner == _source && Shots.Contains(p);
        }

        internal static bool Begin(PlayerController player, int resetSeq, bool wall)
        {
            if (Active || resetSeq <= 0 || player == null || player.specRigidbody == null
                || player.specRigidbody.HitboxPixelCollider == null) return false;
            _player = player;
            _target = player.specRigidbody.HitboxPixelCollider.UnitCenter;
            _sides = _side = 0;
            _episode = resetSeq;
            Wall = wall;
            _fireSeq = _frame = 0;
            _failed = false;
            Hits.Clear();
            Crossings.Clear();
            _player.OnHitByProjectile += OnHit;
            Active = true;
            return true;
        }

        private static void OnHit(Projectile p, PlayerController player)
        {
            if (Owns(p) && player == _player && !Hits.Contains(p.GetInstanceID()))
                Hits.Add(p.GetInstanceID());
        }

        internal static void Cross(Projectile p)
        {
            if (Owns(p) && !Crossings.Contains(p.GetInstanceID())) Crossings.Add(p.GetInstanceID());
        }

        private static void Numbers(StringBuilder sb, List<int> ids)
        {
            sb.Append('[');
            for (int i = 0; i < ids.Count; i++)
            {
                if (i > 0) sb.Append(',');
                sb.Append(ids[i]);
            }
            sb.Append(']');
        }

        private static void ClearShots(bool disconnected)
        {
            int removed = 0, remaining = 0;
            foreach (Projectile shot in Shots)
            {
                if (shot == null) continue;
                if (EtgGymPlugin.IsActiveProjectile(shot)) removed++;
                StaticReferenceManager.RemoveProjectile(shot);
                shot.gameObject.SetActive(false);
                if (EtgGymPlugin.IsActiveProjectile(shot)
                    || StaticReferenceManager.AllProjectiles.Contains(shot)) remaining++;
                UnityEngine.Object.Destroy(shot.gameObject);
            }
            if (_source != null) UnityEngine.Object.Destroy(_source.gameObject);
            if (Wall && _fireSeq != 0)
            {
                var sb = new StringBuilder();
                sb.Append("{\"reset\":").Append(_episode).Append(",\"fire\":").Append(_fireSeq)
                  .Append(",\"disconnect\":").Append(disconnected ? "true" : "false")
                  .Append(",\"removed\":").Append(removed).Append(",\"remaining\":").Append(remaining)
                  .Append(",\"ids\":");
                Numbers(sb, Ids);
                _cleanup = sb.Append('}').ToString();
                EtgGymPlugin.LogSource.LogInfo("[wall] cleanup " + _cleanup);
            }
            Shots.Clear();
            Ids.Clear();
            _source = null;
        }

        internal static void End(bool disconnected = false)
        {
            if (!Active) return;
            Active = false;
            Timed = false;
            if (_player != null) _player.OnHitByProjectile -= OnHit;
            if (!_failed) ClearShots(disconnected); // Failed Fire already recorded its rollback.
            Wall = false;
            _player = null;
        }

        internal static void Fire(int seq, bool wall)
        {
            if (!Active || Wall != wall || _fireSeq != 0 || seq <= _episode) return;
            _fireSeq = seq;
            GameObject origin = null, instance = null;
            try
            {
                if (_player == null || !ArenaController.IsFixedArenaReady
                    || _player.CurrentRoom != ArenaController.FixedArenaRoom)
                    throw new InvalidOperationException("Course room changed");
                var actor = EnemyDatabase.GetOrLoadByName(ArenaController.BulletKinPrefab);
                var bank = actor != null ? actor.GetComponent<AIBulletBank>() : null;
                var entry = bank != null ? bank.GetBullet("default") : null;
                if (entry == null || entry.BulletObject == null)
                    throw new InvalidOperationException("Default projectile unavailable");

                Vector3 pos = Origin();
                float angle = _side == 2 ? 180f : _side == 3 ? 90f : _side == 4 ? 0f : -90f;
                string name = Wall ? "EtgGym.Wall" : "EtgGym.SingleShot";
                origin = new GameObject(name);
                origin.SetActive(false);
                origin.transform.position = pos;
                // Attribution only. No timer, dungeon placement, trigger volume or auto-fire.
                _source = origin.AddComponent<ProjectileTrapController>();
                _source.enabled = false;
                _source.LocalTimeScale = 1f;
                _frame = Time.frameCount;
                for (int i = 0; i < (Wall ? Width : 1); i++)
                {
                    Vector3 spawn = pos;
                    if (_side == 2 || _side == 4) spawn.y += (i - 13) * .65f;
                    else if (Wall) spawn.x += (i - 15) * .65f;
                    instance = SpawnManager.SpawnProjectile(entry.BulletObject, spawn,
                        Quaternion.Euler(0f, 0f, angle), true);
                    Projectile shot = instance != null ? instance.GetComponent<Projectile>() : null;
                    if (shot == null) throw new InvalidOperationException("No projectile");
                    Shots.Add(shot);
                    instance = null;
                    int id = shot.GetInstanceID();
                    if (shot.specRigidbody == null || shot.baseData == null || id == 0 || Ids.Contains(id)
                        || Time.frameCount != _frame)
                        throw new InvalidOperationException("Invalid course projectile");
                    Ids.Add(id);
                    shot.baseData = new ProjectileData(shot.baseData);
                    shot.baseData.speed = 5f;
                    shot.baseData.damage = .5f;
                    shot.baseData.range = 20f;
                    shot.Owner = null;
                    shot.Shooter = null;
                    shot.TrapOwner = _source;
                    shot.OwnerName = name;
                    shot.collidesWithPlayer = true;
                    shot.collidesWithEnemies = false;
                    shot.UpdateSpeed();
                    shot.UpdateCollisionMask();
                }
            }
            catch (Exception ex)
            {
                _failed = true;
                if (instance != null) { instance.SetActive(false); UnityEngine.Object.Destroy(instance); }
                if (_source == null && origin != null) UnityEngine.Object.Destroy(origin);
                ClearShots(false);
                EtgGymPlugin.LogSource.LogError("[course] " + ex);
            }
        }

        internal static void Append(StringBuilder sb)
        {
            if (!Active) return;
            if (Wall)
            {
                sb.Append(",\"course\":{\"version\":2,\"reset\":").Append(_episode)
                  .Append(",\"fire\":").Append(_fireSeq).Append(",\"frame\":").Append(_frame)
                  .Append(",\"ids\":");
                Numbers(sb, Ids);
                if (Timed) sb.Append(",\"slot\":").Append(_slot).Append(",\"skipped\":").Append(_skipped);
                if (Timed && _sides != 0) sb.Append(",\"side\":").Append(_side);
                sb.Append(",\"hits\":");
                Numbers(sb, Hits);
                sb.Append(",\"crossings\":");
                Numbers(sb, Crossings);
                sb.Append(",\"cleanup\":").Append(_cleanup)
                  .Append(",\"failed\":").Append(_failed ? "true" : "false").Append('}');
                return;
            }
            sb.Append(",\"course\":{\"version\":1,\"reset\":").Append(_episode)
              .Append(",\"fire\":").Append(_fireSeq)
              .Append(",\"id\":").Append(Ids.Count == 1 ? Ids[0] : 0)
              .Append(",\"hit\":").Append(Hits.Count > 0 ? "true" : "false")
              .Append(",\"cross\":").Append(Crossings.Count > 0 ? "true" : "false")
              .Append(",\"failed\":").Append(_failed ? "true" : "false").Append('}');
        }
    }
}
