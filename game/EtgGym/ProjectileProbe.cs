using System.Collections.Generic;
using System.Globalization;
using System.Text;
using UnityEngine;

namespace EtgGym
{
    // Optional diagnostics only. A pooled Projectile may represent multiple shots.
    internal sealed class ProjectileProbe
    {
        private readonly Dictionary<Projectile, int> _ids = new Dictionary<Projectile, int>();
        private readonly List<int> _crossed = new List<int>();
        private int _next;
        private string _launch;
        internal bool Enabled { get; private set; }

        internal void Reset(bool enabled)
        {
            if (Enabled)
            {
                StaticReferenceManager.ProjectileAdded -= Added;
                StaticReferenceManager.ProjectileRemoved -= Removed;
            }
            Enabled = enabled;
            _ids.Clear();
            _launch = null;
            _crossed.Clear();
            if (Enabled)
            {
                StaticReferenceManager.ProjectileAdded += Added;
                StaticReferenceManager.ProjectileRemoved += Removed;
            }
        }

        private void Added(Projectile p)
        {
            if (p != null) _ids[p] = ++_next;
        }

        private void Removed(Projectile p)
        {
            if (!object.ReferenceEquals(p, null)) _ids.Remove(p);
        }

        private int Id(Projectile p)
        {
            int id;
            if (!_ids.TryGetValue(p, out id)) _ids[p] = id = ++_next;
            return id;
        }

        internal void Cross(Projectile p)
        {
            if (!Enabled) return;
            int id = Id(p);
            if (!_crossed.Contains(id)) _crossed.Add(id);
        }

        private static string Num(float value)
        {
            return float.IsNaN(value) || float.IsInfinity(value)
                ? "null" : value.ToString("R", CultureInfo.InvariantCulture);
        }

        private static void Vector(StringBuilder sb, Vector2 v)
        {
            sb.Append('[').Append(Num(v.x)).Append(',').Append(Num(v.y)).Append(']');
        }

        private static void Box(StringBuilder sb, PixelCollider box)
        {
            if (box == null) { sb.Append("null"); return; }
            sb.Append('[');
            Vector(sb, box.UnitCenter);
            sb.Append(',');
            Vector(sb, box.UnitDimensions);
            sb.Append(']');
        }

        private void Shot(StringBuilder sb, Projectile p)
        {
            var owner = p.Owner as AIActor;
            var body = p.specRigidbody;
            var behavior = p.braveBulletScript;
            var b = behavior != null && behavior.isActiveAndEnabled ? behavior.bullet : null;
            sb.Append("{\"id\":").Append(Id(p));
            if (ProjectileCourse.Wall && ProjectileCourse.Owns(p))
                sb.Append(",\"course_id\":").Append(p.GetInstanceID());
            sb.Append(",\"owner\":\"").Append(owner != null ? owner.EnemyGuid : "").Append('"')
              .Append(",\"scripted\":").Append(p.IsBulletScript ? "true" : "false")
              .Append(",\"local\":").Append(Num(owner != null ? owner.LocalTimeScale : 1f))
              .Append(",\"pos\":");
            Vector(sb, p.transform.position);
            sb.Append(",\"nominal\":");
            Vector(sb, p.Direction * p.Speed);
            sb.Append(",\"body\":");
            if (body != null) Vector(sb, body.Velocity);
            else sb.Append("null");
            sb.Append(",\"box\":");
            Box(sb, body != null ? body.PrimaryPixelCollider : null);
            sb.Append(",\"script\":");
            if (b == null) sb.Append("null");
            else
            {
                sb.Append("{\"v\":");
                Vector(sb, b.Velocity);
                sb.Append(",\"speed\":").Append(Num(b.Speed))
                  .Append(",\"scale\":").Append(Num(b.TimeScale))
                  .Append(",\"manual\":").Append(b.ManualControl ? "true" : "false")
                  .Append(",\"disabled\":").Append(b.DisableMotion ? "true" : "false").Append('}');
            }
            sb.Append('}');
        }

        private void Snapshot(StringBuilder sb, PixelCollider playerBox, HashSet<Projectile> incoming)
        {
            sb.Append("{\"time\":").Append(Num(Time.time))
              .Append(",\"frame\":").Append(Time.frameCount)
              .Append(",\"mult\":").Append(Num(Projectile.EnemyBulletSpeedMultiplier))
              .Append(",\"player\":");
            Box(sb, playerBox);
            sb.Append(",\"shots\":[");
            bool first = true;
            var shots = StaticReferenceManager.AllProjectiles;
            for (int i = 0; i < shots.Count; ++i)
            {
                var p = shots[i];
                if (incoming == null ? !EtgGymPlugin.IsActiveProjectile(p)
                                       || (!(p.Owner is AIActor) && !ProjectileCourse.Owns(p))
                                     : !RollEvidence.Hostile(p) || p.specRigidbody == null
                                       || p.specRigidbody.PrimaryPixelCollider == null) continue;
                if (!first) sb.Append(',');
                first = false;
                Shot(sb, p);
            }
            sb.Append(']');
            if (incoming != null)
            {
                sb.Append(",\"incoming\":[");
                first = true;
                foreach (var p in incoming)
                {
                    if (!first) sb.Append(',');
                    first = false;
                    sb.Append(Id(p));
                }
                sb.Append(']');
            }
            sb.Append('}');
        }

        internal void Launch(PixelCollider playerBox, HashSet<Projectile> incoming)
        {
            if (!Enabled) return;
            _crossed.Clear();
            var sb = new StringBuilder();
            Snapshot(sb, playerBox, incoming);
            _launch = sb.ToString();
        }

        internal void Append(StringBuilder sb, PlayerController player)
        {
            if (!Enabled) return;
            sb.Append(",\"shot_probe\":{\"current\":");
            Snapshot(sb, player.specRigidbody.HitboxPixelCollider, null);
            sb.Append(",\"launch\":").Append(_launch ?? "null");
            _launch = null; // Only the receipt acknowledging this launch carries the snapshot.
            sb.Append(",\"crossed\":[");
            for (int i = 0; i < _crossed.Count; ++i)
            {
                if (i != 0) sb.Append(',');
                sb.Append(_crossed[i]);
            }
            sb.Append("]}");
        }
    }
}
