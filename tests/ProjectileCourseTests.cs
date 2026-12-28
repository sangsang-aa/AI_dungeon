// Compile with ProjectileCourse.cs and Net/TcpServer.cs, without the Unity runtime.
using System;
using System.Collections.Generic;
using System.Text;
using UnityEngine;
using EtgGym;
using EtgGym.Net;

namespace UnityEngine
{
    public struct Vector2
    {
        public float x, y;
        public static Vector2 up { get { return new Vector2 { y = 1 }; } }
        public static Vector2 operator *(Vector2 v, float k) { v.y *= k; return v; }
        public static Vector2 operator +(Vector2 a, Vector2 b) { a.y += b.y; return a; }
    }
    public struct Vector3
    {
        public float x, y;
        public static implicit operator Vector3(Vector2 v) { return new Vector3 { x=v.x, y=v.y }; }
    }
    public class Quaternion
    {
        public float angle;
        public static Quaternion Euler(float x, float y, float z) { return new Quaternion { angle=z }; }
    }
    public static class Time { public static int frameCount = 123; }
    public static class Object { public static void Destroy(GameObject obj) { obj.destroyed = true; } }
    public class GameObject
    {
        public GameObject(string name) {}
        public GameObject transform { get { return this; } }
        public bool active = true, destroyed;
        public Vector3 position;
        public void SetActive(bool value) { active = value; }
        internal ProjectileTrapController trap;
        internal Projectile p;
        public T AddComponent<T>() where T:class
        {
            trap = new ProjectileTrapController { gameObject = this };
            return trap as T;
        }
        public T GetComponent<T>() where T:class { return p as T; }
    }
}
namespace BepInEx.Logging
{
    public class ManualLogSource
    {
        public void LogInfo(string message) {}
        public void LogError(string message) {}
    }
}
namespace EtgGym.Arena
{
    static class ArenaController
    {
        internal static bool IsFixedArenaReady = true;
        internal const string BulletKinPrefab = "BulletMan";
        internal static object FixedArenaRoom = new object();
    }
}
namespace EtgGym
{
    static class EtgGymPlugin
    {
        internal static BepInEx.Logging.ManualLogSource LogSource = new BepInEx.Logging.ManualLogSource();
        internal static bool IsActiveProjectile(Projectile shot) { return shot.gameObject.active; }
    }
    class PlayerController
    {
        internal PlayerController specRigidbody { get { return this; } }
        internal PlayerController HitboxPixelCollider { get { return this; } }
        internal Vector2 UnitCenter = new Vector2 { x=11.25f, y=11.125f };
        internal object CurrentRoom = Arena.ArenaController.FixedArenaRoom;
        internal Action<Projectile, PlayerController> OnHitByProjectile;
    }
    class ProjectileTrapController
    {
        public GameObject gameObject;
        public bool enabled;
        public float LocalTimeScale;
    }
    class ProjectileData
    {
        public ProjectileData(ProjectileData other) {}
        public float speed, damage, range;
    }
    class Projectile
    {
        static int next;
        int id = ++next;
        public int GetInstanceID() { return id; }
        public GameObject gameObject;
        public object specRigidbody = new object(), Owner, Shooter;
        public ProjectileData baseData = new ProjectileData(null);
        public ProjectileTrapController TrapOwner;
        public string OwnerName;
        public float Angle;
        public bool collidesWithPlayer, collidesWithEnemies;
        public void UpdateSpeed() {}
        public void UpdateCollisionMask() {}
    }
    class AIBulletBank
    {
        public T GetComponent<T>() where T:class { return this as T; }
        public AIBulletBank GetBullet(string name) { return this; }
        public GameObject BulletObject = new GameObject("bullet");
    }
    static class EnemyDatabase
    {
        public static AIBulletBank GetOrLoadByName(string name) { return new AIBulletBank(); }
    }
    static class StaticReferenceManager
    {
        public static List<Projectile> AllProjectiles = new List<Projectile>();
        public static void RemoveProjectile(Projectile p) { AllProjectiles.Remove(p); }
    }
    static class SpawnManager
    {
        public static int failAt;
        public static GameObject SpawnProjectile(GameObject prefab, Vector3 pos, Quaternion q, bool unpooled)
        {
            if (!unpooled) throw new Exception("pooling");
            var list = StaticReferenceManager.AllProjectiles;
            if (list.Count + 1 == failAt) return null;
            var obj = new GameObject("shot") { position = pos };
            obj.p = new Projectile { gameObject = obj, Angle = q.angle };
            list.Add(obj.p);
            return obj;
        }
    }
    public static class ProjectileCourseTests
    {
        static void Check(bool ok, string label) { if (!ok) throw new Exception(label); }
        static string Status()
        {
            var sb = new StringBuilder();
            ProjectileCourse.Append(sb);
            return sb.ToString();
        }
        public static void Run()
        {
            var tcp = new TcpServer(0);
            TcpAction action;
            string reset = "{\"seq\":1,\"wall_row\":1,\"reset\":1,\"shot_velocity\":1,\"shot_probe\":1}";
            tcp.OnActionLine(reset.Replace("\"shot_probe\":1", "\"shot_probe\":0"));
            tcp.OnActionLine(reset.Replace("\"seq\":1", "\"seq\":1,\"single_shot\":1"));
            tcp.OnActionLine(reset.Replace("\"reset\":1", "\"reset\":2"));
            foreach (string extra in new[] { ",\"move\":-1", ",\"aim\":1", ",\"wall_fire\":1",
                    ",\"red_shotgun\":3", ",\"course_fire\":1", ",\"shot_probe\":1", ".5" })
                tcp.OnActionLine("{\"seq\":2,\"wall_fire\":1" + extra + "}");
            Check(!tcp.TryGetAction(out action), "mixed or unprobed command");
            string layout = "{\"seq\":1,\"reset\":1,\"shot_velocity\":1,\"red_shotgun\":3,\"red_layout\":10203}";
            foreach (string bad in new[] { layout.Replace("10203","0"), layout.Replace("10203","10203.2"),
                    layout.Replace("10203","10203,\"move\":1"), layout.Replace("10203","10203,\"red_layout\":405"),
                    layout.Replace("10203","10203,\"wall_row\":1"), layout.Replace("shotgun\":3","shotgun\":2") })
                tcp.OnActionLine(bad);
            Check(!tcp.TryGetAction(out action), "invalid red command");
            string attack = layout.Replace("10203","10203,\"attack_probe\":1");
            tcp.OnActionLine(attack.Replace("attack_probe\":1", "attack_probe\":0"));
            tcp.OnActionLine(attack.Replace("10203", "10203,\"attack_probe\":1"));
            tcp.OnActionLine(attack.Replace("\"red_layout\":10203,", ""));
            Check(!tcp.TryGetAction(out action), "bad attack probe");
            string timed = layout.Replace("10203","10203,\"red_trap\":1");
            tcp.OnActionLine(timed.Replace("10203","102"));
            tcp.OnActionLine(timed.Replace("red_trap\":1","red_trap\":2"));
            foreach (string bad in new[] { "12345", "123455", "112233", "123412.0", "1234123", "0123412" })
                tcp.OnActionLine(timed.Replace("red_trap\":1","red_trap\":"+bad));
            Check(!tcp.TryGetAction(out action), "invalid trap configuration");
            string mixed = attack.Replace("10203","10203,\"red_trap\":123412,\"mixed_eval\":1");
            string probe = attack.Replace("10203","10203,\"damage_probe\":1");
            foreach (string bad in new[] {probe.Replace("10203","102"),probe.Replace("reset\":1","reset\":0"),
                probe.Replace("damage_probe\":1","damage_probe\":0"),probe.Replace("10203","10203,\"damage_probe\":1"),
                probe.Replace("\"attack_probe\":1","\"move\":0"),probe.Replace("10203","10203,\"red_trap\":1"),
                mixed.Replace("10203","10203,\"damage_probe\":1"),"{\"seq\":2,\"damage_probe\":1}"})
                tcp.OnActionLine(bad);
            Check(!tcp.TryGetAction(out action), "invalid damage probe");
            foreach (string bad in new[] {mixed.Replace("123412","1"), mixed.Replace("10203","102"),
                    mixed.Replace("\"attack_probe\":1","\"move\":0"), mixed.Replace("mixed_eval\":1","mixed_eval\":2"),
                    mixed.Replace("mixed_eval\":1","mixed_eval\":1,\"mixed_eval\":1"),
                    mixed.Replace("\"red_trap\":123412,","")})
                tcp.OnActionLine(bad);
            Check(!tcp.TryGetAction(out action), "unqualified mixed roster");
            string diagnostic = mixed.Replace("10203", "10203,\"body_probe\":1,\"damage_probe\":1");
            string plainMixed = diagnostic.Replace("\"red_trap\":123412,", "");
            foreach (string invalid in new[] {diagnostic.Replace("123412", "1"),
                plainMixed.Replace("10203", "102"), plainMixed.Replace("\"body_probe\":1,", ""),
                plainMixed.Replace("\"damage_probe\":1,", ""), plainMixed.Replace("reset\":1", "reset\":0"),
                plainMixed.Replace("attack_probe\":1", "attack_probe\":0")})
                tcp.OnActionLine(invalid);
            Check(!tcp.TryGetAction(out action), "invalid mixed diagnostics");
            foreach (string extra in new[] {"0","101","113","104104","204002","404","104.0","104,\"mixed_extra\":205"})
                tcp.OnActionLine(diagnostic.Replace("10203", "10203,\"mixed_extra\":" + extra));
            tcp.OnActionLine(mixed.Replace("10203", "10203,\"mixed_extra\":104"));
            Check(!tcp.TryGetAction(out action), "invalid extra roster");
            string body = "{\"seq\":2,\"reset\":1,\"body_probe\":1}";
            foreach (string bad in new[] {body.Replace("reset\":1","reset\":0"),
                body.Replace("probe\":1","probe\":0"),body.Replace("probe\":1","probe\":1.0"),
                body.Replace("probe\":1","probe\":1,\"body_probe\":1"),
                body.Replace("seq\":2","seq\":2,\"roll\":1"),
                body.Replace("seq\":2","seq\":2,\"red_shotgun\":4"),
                reset.Replace("seq\":1","seq\":1,\"body_probe\":1"),
                mixed.Replace("10203","10203,\"body_probe\":1")})
                tcp.OnActionLine(bad);
            Check(!tcp.TryGetAction(out action), "invalid body probe");
            foreach (int code in new[] {104, 204312})
            {
                tcp.OnActionLine(diagnostic.Replace("10203", "10203,\"mixed_extra\":" + code));
                Check(tcp.TryGetAction(out action) && action.MixedExtra == code, "extra roster");
            }
            foreach (string validMixed in new[] {diagnostic, plainMixed})
            {
                tcp.OnActionLine(validMixed);
                Check(tcp.TryGetAction(out action) && action.MixedEval && action.BodyProbe
                    && action.DamageProbe && action.AttackProbe && action.RedLayout == 10203
                    && action.TrapSides == (validMixed == diagnostic ? 123412 : 0), "mixed diagnostics");
            }
            foreach (string valid in new[] {body,body.Replace("seq\":2","seq\":2,\"red_shotgun\":0"),
                    layout.Replace("10203","10203,\"body_probe\":1"), probe.Replace("10203","10203,\"body_probe\":1")})
            {
                tcp.OnActionLine(valid);
                Check(tcp.TryGetAction(out action) && action.BodyProbe &&
                    action.AttackProbe == valid.Contains("attack_probe") &&
                    action.DamageProbe == valid.Contains("damage_probe") &&
                    (action.RedLayout != 0) == valid.Contains("red_layout"), "body probe");
            }
            foreach (string valid in new[] {probe,probe.Replace("10203","10203,\"red_trap\":123412")})
            {
                tcp.OnActionLine(valid);
                Check(tcp.TryGetAction(out action) && action.DamageProbe && !action.BodyProbe && action.AttackProbe &&
                    action.RedTrap == valid.Contains("red_trap"), "damage probe");
            }
            tcp.OnActionLine(mixed);
            Check(tcp.TryGetAction(out action) && action.MixedEval && action.AttackProbe
                && action.TrapSides==123412 && action.RedLayout==10203, "mixed evaluation");
            tcp.OnActionLine(attack);
            Check(tcp.TryGetAction(out action) && action.AttackProbe && !action.RedTrap && !action.MixedEval && !action.DamageProbe, "attack probe");
            tcp.OnActionLine(timed.Replace("red_trap\":1","red_trap\":123412"));
            Check(tcp.TryGetAction(out action) && action.RedTrap && action.TrapSides==123412,"four sides parser");
            tcp.OnActionLine(timed);
            Check(tcp.TryGetAction(out action) && action.RedTrap && action.RedLayout == 10203,"timed parser");
            tcp.OnActionLine(layout);
            Check(tcp.TryGetAction(out action) && action.RedLayout == 10203 && action.Reset == 1 && !action.AttackProbe, "layout parser");
            tcp.OnActionLine(reset);
            Check(tcp.TryGetAction(out action) && action.Wall && !action.SingleShot, "reset parser");
            tcp.OnActionLine("{\"seq\":2,\"wall_fire\":1}");
            Check(tcp.TryGetAction(out action) && action.FireWall && !action.FireCourse, "fire parser");
            var player = new PlayerController();
            var list = StaticReferenceManager.AllProjectiles;
            Check(ProjectileCourse.Begin(player, 1, true), "begin");
            ProjectileCourse.Fire(1, true);
            ProjectileCourse.Fire(2, false);
            Check(list.Count == 0, "wrong mode or stale seq");
            ProjectileCourse.Fire(2, true);
            ProjectileCourse.Fire(3, true);
            Check(list.Count == 27 && Status().Contains("\"fire\":2"), "one volley");
            for (int i=0; i<27; i++)
            {
                var p = list[i];
                Check(ProjectileCourse.Owns(p) && p.baseData.speed == 5 && p.baseData.damage == .5f
                    && Math.Abs(p.gameObject.position.x - (1.5f + .65f*i)) < .001f
                    && p.gameObject.position.y == 17.125f, "spawn");
            }
            var src = list[0].TrapOwner;
            Check(!ProjectileCourse.Owns(new Projectile { TrapOwner=src }), "foreign shot");
            player.OnHitByProjectile(list[2], player);
            ProjectileCourse.Cross(list[9]);
            ProjectileCourse.Cross(list[9]);
            Check(Status().Contains("\"hits\":[3],\"crossings\":[10]"), "identity");
            var copy = list.ToArray();
            ProjectileCourse.End(true);
            ProjectileCourse.End();
            Check(src.gameObject.destroyed && list.Count == 0 && player.OnHitByProjectile == null
                && Status() == "", "disconnect");
            foreach (var p in copy) Check(!p.gameObject.active && p.gameObject.destroyed, "orphan");
            ProjectileCourse.Begin(player, 4, true);
            Check(Status().Contains("\"disconnect\":true,\"removed\":27,\"remaining\":0"), "proof");
            SpawnManager.failAt = 14;
            ProjectileCourse.Fire(5, true);
            SpawnManager.failAt = 0;
            ProjectileCourse.Fire(6, true);
            Check(Status().Contains("\"failed\":true") && list.Count == 0, "partial rollback");
            ProjectileCourse.End();
            ProjectileCourse.Begin(player, 6, true);
            Check(Status().Contains("\"removed\":13,\"remaining\":0"), "rollback proof");
            ProjectileCourse.End();
            ProjectileCourse.Begin(player, 7, false);
            ProjectileCourse.Fire(8, true);
            Check(list.Count == 0, "no wall in single mode");
            ProjectileCourse.Fire(9, false);
            Check(list.Count == 1 && Status().Contains("\"version\":1") && !Status().Contains("cleanup"),
                  "single shot");
            ProjectileCourse.End();
            Check(ProjectileCourse.BeginTimed(player,10,100f), "timed setup");
            ProjectileCourse.Tick(11,104.99f);
            Check(list.Count==0 && Status().Contains("\"slot\":0"), "early volley");
            ProjectileCourse.Tick(12,105f);
            ProjectileCourse.Tick(13,106f);
            Check(list.Count==27 && Status().Contains("\"fire\":12"), "one timed volley");
            player.UnitCenter.y += 4;
            ProjectileCourse.Tick(14,115f);
            Check(list.Count==0 && Status().Contains("\"skipped\":1"), "unsafe line");
            player.UnitCenter.y -= 4;
            for (int i=0; i<4; i++) ProjectileCourse.Tick(15+i,125f+10*i);
            ProjectileCourse.Tick(19,165f);
            Check(list.Count==27 && Status().Contains("\"slot\":6") && Status().Contains("\"fire\":18"),"six slots");
            ProjectileCourse.End(true);
            Check(!ProjectileCourse.Timed && list.Count==0 && player.OnHitByProjectile==null, "timed cleanup");
            Check(ProjectileCourse.BeginTimed(player,20,0f,123412), "four sides");
            for (int i=0; i<6; i++)
            {
                int side = i%4;
                ProjectileCourse.Tick(21+i,5+10*i);
                Check(list.Count==27 && Status().Contains("\"side\":"+(side+1)), "side count");
                for (int j=0; j<27; j++)
                {
                    var pos = list[j].gameObject.position;
                    float x = side==1 ? 17.25f : side==3 ? 2.75f : 1.5f+.65f*j;
                    float y = side==0 ? 17.125f : side==2 ? 4.375f : 2.3f+.65f*j;
                    Check(Math.Abs(pos.x-x)<.001 && Math.Abs(pos.y-y)<.001 &&
                          list[j].Angle==new float[]{-90,180,90,0}[side] && list[j].baseData.speed==5,"line");
                }
            }
            ProjectileCourse.End(true);
            Check(list.Count==0 && ProjectileCourse.BeginTimed(player,30,0f,123412),"new plan");
            for(int i=0;i<4;i++)
            {
                player.UnitCenter = new Vector2 { x=new float[]{10,14,10,6}[i], y=new float[]{14,10,8,10}[i] };
                ProjectileCourse.Tick(31+i,5+10*i);
                Check(list.Count==0 && Status().Contains("\"skipped\":"+(i+1)),"skip unsafe side");
            }
            ProjectileCourse.End(true);
            player.UnitCenter = new Vector2 { x=11.25f,y=11.125f };
            Check(ProjectileCourse.BeginTimed(player,40,0f),"legacy after sides");
            ProjectileCourse.Tick(41,5);
            Check(list.Count==27 && list[0].Angle==-90 && !Status().Contains("\"side\":"),"legacy restored");
            ProjectileCourse.End(true);
            Check(ProjectileCourse.BeginTimed(player,50,0f,123412,true), "repeat setup");
            for (int i=0; i<31; ++i)
            {
                ProjectileCourse.Tick(51+i,5+10*i);
                Check(list.Count==27 && Status().Contains("\"slot\":"+(i+1)+",") &&
                      Status().Contains("\"side\":"+"123412"[i%6]), "repeat through five minutes");
            }
            ProjectileCourse.End(true);
        }
    }
}
