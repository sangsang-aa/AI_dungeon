using System.Collections.Generic;
using System.Text;
using UnityEngine;

namespace EtgGym
{
    // Evidence for one successful TCP roll. Never changes collision handling.
    internal sealed class RollEvidence
    {
        private PlayerController _player;
        private SpeculativeRigidbody _body;
        private readonly HashSet<Projectile> _incoming = new HashSet<Projectile>();
        private int _id, _threats;
        private bool _vulnerable, _crossed, _matched, _contact;

        internal readonly ProjectileProbe Probe = new ProjectileProbe();
        internal readonly ShotVelocity Velocity = new ShotVelocity();

        public void Reset(bool probe = false, bool velocityV1 = false)
        {
            Detach();
            Probe.Reset(probe);
            Velocity.Reset(velocityV1);
            _id = _threats = 0;
            _vulnerable = _crossed = _matched = _contact = false;
        }

        private void Detach()
        {
            if (_body != null) _body.OnPreRigidbodyCollision -= OnCollision;
            if (_player != null) _player.OnRolledIntoEnemy -= OnEnemy;
            _player = null;
            _body = null;
            foreach (Projectile shot in _incoming)
                if (shot != null) shot.OnDestruction -= Forget;
            _incoming.Clear();
        }

        private void Forget(Projectile shot)
        {
            // Pooled projectiles may be reused before the next roll.
            shot.OnDestruction -= Forget;
            _incoming.Remove(shot);
        }

        internal static bool Hostile(Projectile shot)
        {
            return shot != null && shot.isActiveAndEnabled
                && (shot.Owner is AIActor || ProjectileCourse.Owns(shot))
                && shot.collidesWithPlayer && shot.ModifiedDamage > 0f;
        }

        public void Start(PlayerController player, bool vulnerable)
        {
            Detach();
            _id++;
            _vulnerable = vulnerable;
            _crossed = _matched = _contact = false;
            _player = player;
            _body = player.specRigidbody;
            _body.OnPreRigidbodyCollision += OnCollision;
            player.OnRolledIntoEnemy += OnEnemy;
            // Same game tick as ForceStartDodgeRoll, before physics moves the player.
            PixelCollider box = _body.HitboxPixelCollider;
            var shots = StaticReferenceManager.AllProjectiles;
            for (int i = 0; box != null && i < shots.Count; ++i)
            {
                Projectile shot = shots[i];
                if (!Hostile(shot) || shot.specRigidbody == null) continue;
                PixelCollider bullet = shot.specRigidbody.PrimaryPixelCollider;
                if (bullet == null) continue;
                Vector2 delta = bullet.UnitCenter - box.UnitCenter;
                Vector2 half = (box.UnitDimensions + bullet.UnitDimensions) * 0.5f;
                Vector2 velocity = Velocity.Read(shot);
                if (Incoming(delta.x, delta.y, half.x, half.y, velocity.x, velocity.y)
                    && _incoming.Add(shot)) shot.OnDestruction += Forget;
            }
            _threats = _incoming.Count;
            Probe.Launch(box, _incoming);
        }

        // Intersect both slab intervals with the next 400 ms at the starting point.
        internal static bool Incoming(float x, float y, float hx, float hy, float vx, float vy)
        {
            float enter = 0f, exit = 0.4f;
            return x * vx + y * vy < 0f
                && Clip(x, hx, vx, ref enter, ref exit)
                && Clip(y, hy, vy, ref enter, ref exit);
        }

        private static bool Clip(float x, float half, float v, ref float enter, ref float exit)
        {
            if (v == 0f) return System.Math.Abs(x) <= half;
            float a = (-half - x) / v, b = (half - x) / v;
            enter = System.Math.Max(enter, System.Math.Min(a, b));
            exit = System.Math.Min(exit, System.Math.Max(a, b));
            return enter <= exit;
        }

        private void OnEnemy(PlayerController player, AIActor enemy)
        {
            _contact = true;
        }

        private void OnCollision(SpeculativeRigidbody self, PixelCollider mine,
                                 SpeculativeRigidbody other, PixelCollider theirs)
        {
            if (_player == null || !_player.IsDodgeRolling || other == null) return;
            if (other.aiActor != null) _contact = true;
            Projectile shot = other.projectile;
            if (mine == null || mine.CollisionLayer != CollisionLayer.PlayerHitBox
                || !Hostile(shot) || self.spriteAnimator == null
                || !self.spriteAnimator.QueryInvulnerabilityFrame()) return;
            _crossed = true;
            ProjectileCourse.Cross(shot);
            if (_incoming.Contains(shot)) _matched = true;
            Probe.Cross(shot);
        }

        public void Append(StringBuilder sb)
        {
            if (_player != null && !_player.IsDodgeRolling) Detach();
            sb.Append(",\"roll\":{\"id\":").Append(_id)
              .Append(",\"vulnerable\":").Append(_vulnerable ? "true" : "false")
              .Append(",\"threats\":").Append(_threats)
              .Append(",\"crossed\":").Append(_crossed ? "true" : "false")
              .Append(",\"matched\":").Append(_matched ? "true" : "false")
              .Append(",\"contact\":").Append(_contact ? "true" : "false").Append("}");
        }
    }
}
