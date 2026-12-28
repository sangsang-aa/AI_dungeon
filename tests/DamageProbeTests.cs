// Offline CLR fixture. Use the locally installed Harmony library, no Unity or game process.
using System;
using System.Text;
using System.Globalization;
using System.Runtime.CompilerServices;
using UnityEngine;

namespace UnityEngine
{
    public struct Vector2 { public float x, y; }
    public static class Time { public static int frameCount = 10; public static float time = 1; }
}

namespace EtgGym
{
    internal class EtgGymPlugin
    {
        public const string Guid = "etggym.offline";
        public static EtgGymPlugin LogSource = new EtgGymPlugin();
        public void LogError(string s) { throw new Exception(s); }
    }
    internal enum DamageCategory { Normal, Collision }
    internal enum CoreDamageTypes { None }
    internal class SpeculativeRigidbody {}
    internal class PixelCollider
    {
        public int CollisionLayer = 4;
        public Vector2 UnitBottomLeft = new Vector2 { x=1.25f };
        public Vector2 UnitDimensions = new Vector2 { x=.5f, y=.75f };
    }
    internal class CollisionData
    {
        public enum CollisionType { Rigidbody }
        public CollisionType collisionType = CollisionType.Rigidbody;
        public SpeculativeRigidbody OtherRigidbody;
        public PixelCollider MyPixelCollider = new PixelCollider(), OtherPixelCollider = new PixelCollider();
        public Vector2 Contact = new Vector2(), Normal = new Vector2();
    }
    internal class HealthHaver
    {
        public float Hp = 3, Armor = 0;
        public bool Immune, Duplicate;
        public bool IsVulnerable { get { return !Immune; } }
        public bool PreventAllDamage { get { return false; } }
        public Action Nested;
        public float GetCurrentHealth() { return Hp; }
        public event Action<float,float,CoreDamageTypes,DamageCategory,Vector2> OnDamaged;
        public event Action<float,float> OnHealthChanged;
        public void Heal()
        {
            Hp = 3;
            if (OnHealthChanged != null) OnHealthChanged(Hp, 3);
        }
        [MethodImpl(MethodImplOptions.NoInlining)]
        public void ApplyDamageDirectional(DamageCategory category)
        {
            if (Immune) return;
            if (Nested != null) { Action a = Nested; Nested = null; a(); return; }
            if (Armor > 0) Armor--;
            else Hp -= .5f;
            if (OnDamaged != null)
            {
                OnDamaged(Hp, 3, CoreDamageTypes.None, category, new Vector2());
                if (Duplicate) OnDamaged(Hp, 3, CoreDamageTypes.None, category, new Vector2());
            }
            if (OnHealthChanged != null) OnHealthChanged(Hp, 3);
            if (Hp == 0) Hp = 1; // death guard
        }
    }
    internal class PlayerController
    {
        public int GetInstanceID() { return -2; }
        public Vector2 CenterPosition { get { return new Vector2 { x=2, y=3 }; } }
        public bool IsDodgeRolling;
        public HealthHaver healthHaver = new HealthHaver();
        public SpeculativeRigidbody specRigidbody = new SpeculativeRigidbody();
        public Action<Projectile,PlayerController> OnHitByProjectile;
    }
    internal class AIActor
    {
        public int Id;
        public Vector2 CenterPosition { get { return new Vector2 { x=4, y=5 }; } }
        public int GetInstanceID() { return Id; }
        public bool Throw, Skip;
        public PlayerController Player;
        [MethodImpl(MethodImplOptions.NoInlining)]
        public void OnCollision(CollisionData collision)
        {
            if (Throw) throw new InvalidOperationException("fixture");
            if (!Skip) Player.healthHaver.ApplyDamageDirectional(DamageCategory.Collision);
        }
    }
    internal static class ProjectileCourse
    {
        public static bool Owns(Projectile shot) { return shot.TrapOwner != null; }
    }
    internal class Projectile
    {
        public int GetInstanceID() { return -17; }
        public PlayerController Player;
        public AIActor Owner;
        public object TrapOwner;
        public int Starts;
        [MethodImpl(MethodImplOptions.NoInlining)]
        public void Start() { Starts++; }
        [MethodImpl(MethodImplOptions.NoInlining)]
        public void OnSpawned() { Start(); }
        [MethodImpl(MethodImplOptions.NoInlining)]
        public void OnDespawned() { Owner = null; TrapOwner = null; }
        [MethodImpl(MethodImplOptions.NoInlining)]
        public void OnDestroy() { Starts = 0; }
        [MethodImpl(MethodImplOptions.NoInlining)]
        public void OnRigidbodyCollision(CollisionData rigidbodyCollision)
        {
            HandleDamage(rigidbodyCollision.OtherRigidbody, rigidbodyCollision.OtherPixelCollider, Player);
        }
        [MethodImpl(MethodImplOptions.NoInlining)]
        public void HandleDamage(SpeculativeRigidbody rigidbody, PixelCollider hitPixelCollider, PlayerController player)
        {
            player.healthHaver.ApplyDamageDirectional(DamageCategory.Normal);
            if (player.OnHitByProjectile != null) player.OnHitByProjectile(this, player);
        }
    }

    public static class DamageProbeTests
    {
        private static PlayerController p = new PlayerController();
        private static int seq;
        private static StringBuilder output = new StringBuilder();
        private static void Check(bool ok) { if (!ok) throw new Exception("damage fixture"); }
        private static void Emit()
        {
            Time.frameCount++;
            Time.time += .0625f;
            seq++;
            var b = new StringBuilder();
            b.Append("{\"seq\":").Append(seq).Append(",\"reset_ack_seq\":1,\"reset_ok\":true,\"player\":{\"hp\":")
                .Append(p.healthHaver.Hp.ToString(CultureInfo.InvariantCulture)).Append("},\"frame\":")
                .Append(Time.frameCount).Append(",\"time\":").Append(Time.time.ToString(CultureInfo.InvariantCulture));
            DamageProbe.Append(b, p, seq);
            output.AppendLine(b.Append("}").ToString());
            DamageProbe.ActionSeq++;
        }
        private static void Begin(bool centers = false)
        {
            p.healthHaver.Hp = 3;
            DamageProbe.Begin(p, 1, centers);
            Emit();
        }
        public static string Run()
        {
            var h = p.healthHaver;
            var a = new AIActor { Player=p, Id=-8 };
            var b = new AIActor { Player=p, Id=-9 };
            var c = new CollisionData { OtherRigidbody=p.specRigidbody };
            var s = new Projectile { Player=p, Owner=a };
            Emit(); // off
            Begin();
            s.OnSpawned();
            DamageProbe.Visible(s);
            h.Immune = true;
            p.IsDodgeRolling = true;
            a.OnCollision(c);
            s.OnRigidbodyCollision(c);
            h.Immune = false;
            p.IsDodgeRolling = false;
            Check(h.Hp == 3 && s.Starts == 1);
            Emit();
            h.Duplicate = true;
            s.OnRigidbodyCollision(c);
            h.Duplicate = false;
            c.MyPixelCollider.CollisionLayer = 7;
            s.OnDespawned();
            s.OnSpawned();
            s.Owner = b;
            DamageProbe.Visible(s);
            a.OnCollision(c);
            Check(h.Hp == 2);
            Emit();
            s.OnRigidbodyCollision(c);
            s.OnDespawned();
            s.Start();
            s.TrapOwner = new object();
            s.HandleDamage(p.specRigidbody, c.OtherPixelCollider, p);
            Check(h.Hp == 1);
            Emit();
            s.OnDestroy();
            h.Armor = 1;
            a.OnCollision(c);
            Check(h.Armor == 0 && h.Hp == 1);
            Emit();
            Begin();
            s.TrapOwner = null;
            s.Owner = a;
            s.OnRigidbodyCollision(c); // no generation after reset
            Emit();
            h.Nested = delegate { h.ApplyDamageDirectional(DamageCategory.Collision); };
            a.OnCollision(c);
            Emit();
            a.Throw = true;
            bool caught = false;
            try { a.OnCollision(c); }
            catch (InvalidOperationException ex) { caught = ex.Message == "fixture"; }
            Check(caught);
            a.Throw = false;
            Emit();
            Emit(); // sticky failure
            Begin();
            for (int i=0; i<6; i++) a.OnCollision(c);
            Check(h.Hp == 1);
            Emit();
            Begin();
            a.Skip = true;
            for (int i=0; i<260; i++) a.OnCollision(c);
            Emit();
            Begin(true);
            a.Skip = false;
            a.OnCollision(c);
            Emit();
            h.Heal();
            Emit();
            DamageProbe.End();
            Check(p.OnHitByProjectile == null);
            a.OnCollision(c);
            Check(h.Hp == 2.5f);
            Emit();
            return output.ToString();
        }
    }
}
