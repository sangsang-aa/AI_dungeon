using System;
using System.Globalization;
using System.Text;
using UnityEngine;

namespace EtgGym
{
    // Current-frame geometry only. Membership and order refer to this snapshot's own collider list.
    internal static class BodyProbe
    {
        private static PlayerController player;

        internal static void Begin(PlayerController target) { player = target; }
        internal static void End() { player = null; }

        private static string F(float v)
        {
            if (float.IsNaN(v) || float.IsInfinity(v)) throw new ArgumentException("invalid body coordinate");
            return v.ToString("R", CultureInfo.InvariantCulture);
        }

        private static void Point(StringBuilder sb, Vector2 p)
        {
            sb.Append('[').Append(F(p.x)).Append(',').Append(F(p.y)).Append(']');
        }

        private static bool Solid(PixelCollider box)
        {
            return box.Enabled && !box.IsTrigger && box.Width > 0 && box.Height > 0;
        }

        private static void AppendActor(StringBuilder sb, GameActor actor, bool enemy)
        {
            int mark = sb.Length;
            try
            {
                SpeculativeRigidbody rb = actor.specRigidbody;
                if (rb == null || rb.PixelColliders == null || rb.PixelColliders.Count == 0)
                {
                    sb.Append(",\"body\":null");
                    return;
                }
                var boxes = rb.PixelColliders;
                sb.Append(",\"body_id\":").Append(actor.GetInstanceID()).Append(",\"body_center\":");
                Point(sb, actor.CenterPosition);
                sb.Append(",\"center_box\":").Append(boxes.IndexOf(rb.HitboxPixelCollider));
                sb.Append(",\"body\":[");
                for (int i = 0; i < boxes.Count; ++i)
                {
                    PixelCollider box = boxes[i];
                    if (box.Enabled && !box.IsTrigger && !Solid(box))
                        throw new ArgumentException("empty active collider");
                    if (i != 0) sb.Append(',');
                    sb.Append("{\"layer\":").Append((int)box.CollisionLayer)
                      .Append(",\"enabled\":").Append(box.Enabled ? "true" : "false")
                      .Append(",\"trigger\":").Append(box.IsTrigger ? "true" : "false")
                      .Append(",\"min\":");
                    Point(sb, box.UnitBottomLeft);
                    sb.Append(",\"size\":");
                    Point(sb, box.UnitDimensions);
                    sb.Append('}');
                }
                sb.Append(']');
                if (!enemy) return;
                var mine = player.specRigidbody;
                if (mine == null || mine.PixelColliders == null || mine.PixelColliders.Count == 0)
                {
                    sb.Append(",\"body_pairs\":null");
                    return;
                }
                bool eligible = mine.CanCollideWith(rb) && !mine.IsGhostCollisionException(rb)
                    && !rb.IsGhostCollisionException(mine);
                sb.Append(",\"body_pairs\":[");
                bool comma = false;
                if (eligible)
                {
                    for (int i = 0; i < mine.PixelColliders.Count; ++i)
                    {
                        PixelCollider a = mine.PixelColliders[i];
                        if (!Solid(a)) continue;
                        for (int j = 0; j < boxes.Count; ++j)
                        {
                            PixelCollider b = boxes[j];
                            if (!Solid(b) || !a.CanCollideWith(b)) continue;
                            if (comma) sb.Append(',');
                            sb.Append('[').Append(i).Append(',').Append(j).Append(']');
                            comma = true;
                        }
                    }
                }
                sb.Append(']');
            }
            catch (Exception)
            {
                // A failed optional read must not corrupt the enclosing observation or imply safety.
                sb.Length = mark;
                sb.Append(",\"body\":null");
            }
        }

        internal static void AppendPlayer(StringBuilder sb, PlayerController target)
        {
            if (player == null) return;
            if (target != player) { End(); return; }
            AppendActor(sb, target, false);
        }

        internal static void AppendEnemy(StringBuilder sb, AIActor actor)
        {
            if (player != null) AppendActor(sb, actor, true);
        }

        internal static void AppendVersion(StringBuilder sb)
        {
            if (player != null) sb.Append(",\"body_version\":1");
        }
    }
}
