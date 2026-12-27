// Compile together with game/EtgGym/ShotVelocity.cs, outside the game.
namespace UnityEngine
{
    public struct Vector2
    {
        public float x, y;
        public Vector2(float x, float y) { this.x = x; this.y = y; }
        public static Vector2 zero { get { return new Vector2(); } }
        public static Vector2 operator *(Vector2 v, float k) { return new Vector2(v.x * k, v.y * k); }
    }
}

namespace EtgGym
{
    public static class ProjectileCourse
    {
        public static bool Owns(Projectile p) { return p.TrapOwner != null && p.Owned; }
    }
    public class AIActor { public float LocalTimeScale = 1; }
    public class Bullet
    {
        public float Speed = 5, TimeScale = 1;
        public bool ManualControl, DisableMotion;
        public UnityEngine.Vector2 Velocity;
    }
    public class Behavior
    {
        public bool isActiveAndEnabled = true;
        public Bullet bullet = new Bullet();
    }
    public class Projectile
    {
        public AIActor TrapOwner;
        public bool Owned;
        public static float EnemyBulletSpeedMultiplier = 1;
        public AIActor Owner = new AIActor();
        public UnityEngine.Vector2 Direction = new UnityEngine.Vector2(1, 0);
        public float Speed = 8;
        public bool IsBulletScript = true;
        public Behavior braveBulletScript = new Behavior();
    }

    public static class ShotVelocityTests
    {
        static void Check(bool ok, string label)
        {
            if (!ok) throw new System.Exception(label);
        }

        static void Reject(Projectile p, string label)
        {
            var mode = new ShotVelocity();
            mode.Reset(true);
            mode.Read(p);
            Check(!mode.Valid, label);
            mode.Read(new Projectile());
            Check(!mode.Valid, "invalid launch must remain flagged");
            mode.Reset(true);
            Check(mode.Valid, "reset");
        }

        public static void Run()
        {
            var p = new Projectile();
            var mode = new ShotVelocity();
            mode.Reset(false);
            Check(mode.Read(p).x == 8, "legacy");
            mode.Reset(true);
            Check(mode.Read(p).x == 5 && mode.Valid, "fallback");
            p.Direction = new UnityEngine.Vector2(.6f, -.8f);
            var v = mode.Read(p);
            Check(v.x == 3 && v.y == -4 && mode.Valid, "diagonal");
            p.braveBulletScript.bullet.Velocity = new UnityEngine.Vector2(-5, 0);
            Check(mode.Read(p).x == -5 && mode.Valid, "script");
            Check(mode.Read(new Projectile { IsBulletScript = false }).x == 8 && mode.Valid, "ordinary");
            Reject(new Projectile { Owner = null }, "owner");
            var course = new Projectile { Owner = null, TrapOwner = new AIActor(), IsBulletScript = false };
            Reject(course, "foreign trap");
            course.Owned = true;
            Check(mode.Read(course).x == 8 && mode.Valid, "course");
            course.TrapOwner.LocalTimeScale = .5f;
            Reject(course, "course timescale");
            Reject(new Projectile { Owner = new AIActor { LocalTimeScale = .5f } }, "local");
            Reject(new Projectile { Speed = float.PositiveInfinity }, "nominal");
            Reject(new Projectile { Direction = UnityEngine.Vector2.zero }, "direction");
            Reject(new Projectile { braveBulletScript = null }, "behavior");
            Reject(new Projectile { braveBulletScript = new Behavior { isActiveAndEnabled = false } }, "inactive");
            Reject(new Projectile { braveBulletScript = new Behavior { bullet = null } }, "missing");
            foreach (Bullet b in new[] {
                new Bullet { TimeScale = 2 }, new Bullet { ManualControl = true },
                new Bullet { DisableMotion = true }, new Bullet { Speed = -1 },
                new Bullet { Speed = float.NaN },
                new Bullet { Velocity = new UnityEngine.Vector2(0, float.NaN) } })
                Reject(new Projectile { braveBulletScript = new Behavior { bullet = b } }, "unsupported script");
            Projectile.EnemyBulletSpeedMultiplier = .5f;
            try { Reject(new Projectile { IsBulletScript = false }, "multiplier"); }
            finally { Projectile.EnemyBulletSpeedMultiplier = 1; }
        }
    }
}
