using Microsoft.Data.Sqlite;
using System.IO;
using System.IO.Compression;
using System.Text.Json;

namespace Dealer;

internal sealed partial class Sync
{
    internal static string StaticFile=>Path.Combine(Root,"sde.db");

    internal static Item[] ReadStatic(string file,long? expected=null)
    {
        using var db=Data.Open(file);
        using var cmd=db.CreateCommand();
        if(expected.HasValue)
        {
            cmd.CommandText="SELECT 1 FROM sqlite_master WHERE type='table' AND name='type_materials' AND (SELECT count(*) FROM pragma_table_info('types') WHERE name IN ('group_id','category_id'))=2";
            if(cmd.ExecuteScalar()==null)return [];
        }
        cmd.CommandText="SELECT build,items FROM catalog";
        using var r=cmd.ExecuteReader();
        if(!r.Read() || expected.HasValue && r.GetInt64(0)!=expected.Value)return [];
        return Data.ReadCatalog(new MemoryStream((byte[])r[1]));
    }

    internal Item[] Import(string file,string target,long build=0)
    {
        stop.ThrowIfCancellationRequested();
        using(var zip=ZipFile.OpenRead(file))
        {
            using var meta=new StreamReader(zip.GetEntry("_sde.jsonl")?.Open()??throw new InvalidDataException("缺少 SDE 版本信息"));
            using var version=JsonDocument.Parse(meta.ReadLine()??"{}");
            long actual=version.RootElement.GetProperty("buildNumber").GetInt64();
            if(actual<=0 || build!=0 && actual!=build)throw new InvalidDataException("SDE 版本与下载清单不符，请稍后重试");
            build=actual;
        }
        report("解析 SDE 物品与分组");
        var items=Parse(file);
        string temp=target+"."+Path.GetRandomFileName();
        try
        {
            WriteStatic(file,temp,build,items);
            stop.ThrowIfCancellationRequested();
            report("校验临时 SDE 库完整性与物品目录");
            var info=Backup.Inspect(temp);
            if(info.Kind!="独立 SDE 库" || info.Types!=items.Length || !ReadStatic(temp,build).SequenceEqual(items))
                throw new InvalidDataException("SDE 物品回读不一致，已停止替换。");
            stop.ThrowIfCancellationRequested();
            if(File.Exists(target) && new FileInfo(target).Length>0)
            {
                report("备份并验证上一版 SDE");
                Backup.SaveStatic(target,report);
            }
            stop.ThrowIfCancellationRequested();
            File.Move(temp,target,true);
            return items;
        }
        finally {File.Delete(temp);}
    }

    internal sealed class StaticInsert : IDisposable
    {
        readonly SqliteCommand command;
        readonly SqliteParameter[] parameters;
        readonly string table;
        int written;

        internal StaticInsert(SqliteTransaction tx,string table,int count)
        {
            this.table=table;
            command=tx.Connection!.CreateCommand();
            command.Transaction=tx;
            parameters=new SqliteParameter[count];
            for(int i=0;i<count;i++)parameters[i]=command.Parameters.AddWithValue("$p"+i,0);
            command.CommandText=$"INSERT INTO {table} VALUES("+string.Join(",",parameters.Select(p=>p.ParameterName))+")";
            if(table=="activity_skills")command.CommandText+=" ON CONFLICT(blueprint_type_id,activity,skill_type_id) DO UPDATE SET level=max(level,excluded.level)";
        }

        internal void Add(params object?[] values)
        {
            if(values.Length!=parameters.Length)throw new InvalidDataException($"{table} 写入字段数不匹配");
            try
            {
                for(int i=0;i<parameters.Length;i++)parameters[i].Value=values[i]??DBNull.Value;
                command.ExecuteNonQuery();
                written++;
            }
            catch(Exception ex)
            {
                throw new InvalidDataException($"SDE 表 {table} 第 {written+1} 条写入失败（ID {values[0]}） · {ex.Message}",ex);
            }
        }

        public void Dispose()=>command.Dispose();
    }

    void WriteStatic(string file,string temp,long build,Item[] items)
    {
        using var archive=ZipFile.OpenRead(file);
        using var db=new SqliteConnection(new SqliteConnectionStringBuilder{DataSource=temp,Pooling=false}.ToString());
        db.Open();
        using var tx=db.BeginTransaction();
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        cmd.CommandText="""
            CREATE TABLE catalog(build INTEGER,items BLOB);
            CREATE TABLE types(type_id INTEGER PRIMARY KEY,name TEXT,name_en TEXT,portion_size INTEGER,group_id INTEGER,category_id INTEGER);
            CREATE TABLE random_refining(type_id INTEGER PRIMARY KEY);
            CREATE TABLE type_materials(type_id INTEGER,material_type_id INTEGER,quantity INTEGER,PRIMARY KEY(type_id,material_type_id));
            CREATE TABLE prices(type_id INTEGER PRIMARY KEY,average_price REAL);
            CREATE TABLE blueprint_activities(blueprint_type_id INTEGER,activity TEXT,time INTEGER,PRIMARY KEY(blueprint_type_id,activity));
            CREATE TABLE activity_materials(blueprint_type_id INTEGER,activity TEXT,material_type_id INTEGER,quantity INTEGER,PRIMARY KEY(blueprint_type_id,activity,material_type_id));
            CREATE TABLE activity_products(blueprint_type_id INTEGER,activity TEXT,product_type_id INTEGER,quantity INTEGER,probability REAL,PRIMARY KEY(blueprint_type_id,activity,product_type_id));
            CREATE TABLE activity_skills(blueprint_type_id INTEGER,activity TEXT,skill_type_id INTEGER,level INTEGER,PRIMARY KEY(blueprint_type_id,activity,skill_type_id));
            CREATE TABLE solar_systems(system_id INTEGER PRIMARY KEY,name TEXT,name_en TEXT,security_status REAL);
            CREATE TABLE gates(origin INTEGER,dest INTEGER,PRIMARY KEY(origin,dest));
            """;
        cmd.ExecuteNonQuery();
        using var buffer=new MemoryStream();
        using(var gz=new GZipStream(buffer,CompressionLevel.Fastest,true)) JsonSerializer.Serialize(gz,items);
        cmd.CommandText="INSERT INTO catalog VALUES($build,$blob)";
        cmd.Parameters.AddWithValue("$build",build);
        cmd.Parameters.AddWithValue("$blob",buffer.ToArray());
        cmd.ExecuteNonQuery();

        StaticInsert Insert(string table,int count)=>new(tx,table,count);
        void Read(string name,Action<JsonElement> consume)
        {
            using var input=new StreamReader(archive.GetEntry(name)?.Open()??throw new InvalidDataException("缺少 "+name));
            int number=0;
            while(input.ReadLine() is string line)
            {
                stop.ThrowIfCancellationRequested();
                number++;
                try
                {
                    using var d=JsonDocument.Parse(line);
                    consume(d.RootElement);
                }
                catch(Exception ex) when(ex is not OperationCanceledException)
                {
                    throw new InvalidDataException($"{name} 第 {number} 行 · {ex.Message}",ex);
                }
            }
        }
        report("写入物品名称");
        using var type=Insert("types",6);
        foreach(var item in items){stop.ThrowIfCancellationRequested();type.Add(item.Id,item.Name,item.English,item.Portion,item.GroupId,item.CategoryId);}
        report("导入精炼产出");
        using var randomRefining=Insert("random_refining",1);
        using var refining=Insert("type_materials",3);
        Read("typeMaterials.jsonl",r=>{
            int id=r.GetProperty("_key").GetInt32();
            if(r.TryGetProperty("randomizedMaterials",out _)){randomRefining.Add(id);return;}
            foreach(var product in r.GetProperty("materials").EnumerateArray())
                refining.Add(id,product.GetProperty("materialTypeID").GetInt32(),product.GetProperty("quantity").GetInt64());
        });
        report("导入工业配方、工时与技能");
        using var job=Insert("blueprint_activities",3);
        using var mat=Insert("activity_materials",4);
        using var output=Insert("activity_products",5);
        using var skill=Insert("activity_skills",4);
        Read("blueprints.jsonl",r=>{
            int id=r.GetProperty("_key").GetInt32();
            foreach(var a in r.GetProperty("activities").EnumerateObject())
            {
                job.Add(id,a.Name,a.Value.TryGetProperty("time",out var time)?time.GetInt64():0);
                if(a.Value.TryGetProperty("materials",out var m))
                    foreach(var v in m.EnumerateArray())mat.Add(id,a.Name,v.GetProperty("typeID").GetInt32(),v.GetProperty("quantity").GetInt64());
                if(a.Value.TryGetProperty("products",out var p))
                    foreach(var v in p.EnumerateArray())output.Add(id,a.Name,v.GetProperty("typeID").GetInt32(),v.GetProperty("quantity").GetInt64(),
                        v.TryGetProperty("probability",out var prob)?prob.GetDouble():null);
                if(a.Value.TryGetProperty("skills",out var s))
                    foreach(var v in s.EnumerateArray())skill.Add(id,a.Name,v.GetProperty("typeID").GetInt32(),v.GetProperty("level").GetInt32());
            }
        });
        report("导入星系与星门");
        using var system=Insert("solar_systems",4);
        using var gate=Insert("gates",2);
        Read("mapSolarSystems.jsonl",r=>{
            int id=r.GetProperty("_key").GetInt32();
            var names=r.GetProperty("name");
            string? en=names.TryGetProperty("en",out var english)?english.GetString():null;
            system.Add(id,names.TryGetProperty("zh",out var zh)?zh.GetString():en,en,
                r.TryGetProperty("securityStatus",out var sec)?sec.GetDouble():null);
        });
        Read("mapStargates.jsonl",r=>gate.Add(r.GetProperty("solarSystemID").GetInt32(),r.GetProperty("destination").GetProperty("solarSystemID").GetInt32()));
        cmd.CommandText="""
            SELECT (SELECT count(*) FROM gates)>=10000 AND (SELECT count(*) FROM solar_systems)>=5000
              AND (SELECT count(*) FROM blueprint_activities WHERE activity='manufacturing')>=4000
              AND EXISTS(SELECT 1 FROM activity_materials WHERE activity='reaction')
              AND EXISTS(SELECT 1 FROM activity_skills) AND EXISTS(SELECT 1 FROM type_materials)
              AND NOT EXISTS(SELECT 1 FROM gates g LEFT JOIN solar_systems a ON a.system_id=g.origin
                  LEFT JOIN solar_systems b ON b.system_id=g.dest WHERE a.system_id IS NULL OR b.system_id IS NULL)
            """;
        if((long)cmd.ExecuteScalar()! !=1)throw new InvalidDataException("星门或工业配方数据不完整");
        stop.ThrowIfCancellationRequested();
        tx.Commit();
    }
}
