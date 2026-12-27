using System;
using UnityEngine;

namespace EtgGym
{
    // One mode per TCP reset. A bad launch sample must invalidate the receipt
    // even when the projectile has already disappeared by observation time.
    internal sealed class ShotVelocity
    {
        internal bool Enabled { get; private set; }
        internal bool Valid { get; private set; }

        internal void Reset(bool enabled)
        {
            Enabled = enabled;
            Valid = true;
        }

        private static bool Finite(float x)
        {
            return !float.IsNaN(x) && !float.IsInfinity(x);
        }

        private Vector2 Invalid()
        {
            Valid = false;
            return Vector2.zero;
        }

        internal Vector2 Read(Projectile p)
        {
            Vector2 nominal = p.Direction * p.Speed;
            if (!Enabled) return nominal;
            if (ProjectileCourse.Owns(p))
                return !p.IsBulletScript && p.TrapOwner.LocalTimeScale == 1f
                    && Finite(nominal.x) && Finite(nominal.y) ? nominal : Invalid();

            var owner = p.Owner as AIActor;
            if (owner == null || owner.LocalTimeScale != 1f || Projectile.EnemyBulletSpeedMultiplier != 1f
                || !Finite(nominal.x) || !Finite(nominal.y)) return Invalid();
            if (!p.IsBulletScript) return nominal;

            var behavior = p.braveBulletScript;
            var b = behavior != null && behavior.isActiveAndEnabled ? behavior.bullet : null;
            if (b == null || b.ManualControl || b.DisableMotion || b.TimeScale != 1f
                || !Finite(b.Speed) || b.Speed < 0f) return Invalid();

            Vector2 v = b.Velocity;
            if (!Finite(v.x) || !Finite(v.y)) return Invalid();
            if (v.x != 0f || v.y != 0f || b.Speed == 0f) return v;

            // The script may not have integrated its first frame yet.
            double length = Math.Sqrt((double)nominal.x * nominal.x + (double)nominal.y * nominal.y);
            if (length == 0) return Invalid();
            return new Vector2((float)(nominal.x / length * b.Speed),
                               (float)(nominal.y / length * b.Speed));
        }
    }
}
