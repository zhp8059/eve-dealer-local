using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using Microsoft.Win32;

namespace Dealer;

internal record Material(int Id,string Name,long Base,long Needed,decimal? Reference)
{
    public decimal? Value=>Reference*Needed;
}

internal static class Materials
{
    internal static string Summary(List<Material> rows)
    {
        int missing=rows.Count(m=>m.Reference==null);
        return missing>0?$"{missing} 种材料缺价，无法估算总额。":$"缓存均价参考总额 {rows.Sum(m=>m.Value):N2} ISK · 不含税费、安装及运输";
    }
    internal static long Quantity(long units,int runs,int me,decimal factor,bool reaction)
    {
        if(units<=0 || runs<=0 || me is <0 or >10 || factor is <=0 or >10)
            throw new ArgumentException("流程必须为正整数，ME 为 0 到 10，设施倍率须大于 0 且不超过 10。");
        return Math.Max(runs,checked((long)decimal.Ceiling((decimal)units*runs*(reaction?1m:1m-me/100m)*factor)));
    }

    internal static List<Material> Read(string file,int blueprint,int runs,int me,decimal factor,bool reaction,Holding? instance)
    {
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        cmd.Parameters.AddWithValue("$id",blueprint);
        if(instance!=null)
        {
            cmd.Parameters.AddWithValue("$owner",instance.Scope);
            cmd.Parameters.AddWithValue("$item",instance.Id);
            cmd.CommandText="""
                SELECT quantity,runs,material_efficiency,EXISTS(
                  SELECT 1 FROM industry_jobs WHERE scope=$owner AND blueprint_id=$item AND status IN ('active','paused','ready'))
                FROM blueprints WHERE scope=$owner AND item_id=$item AND type_id=$id
                """;
            using var r=cmd.ExecuteReader();
            if(!r.Read()||r.IsDBNull(2)||r.GetInt32(2)!=me) throw new InvalidOperationException("蓝图已变更，请重新打开库存。");
            if(r.GetBoolean(3)) throw new InvalidOperationException("这张蓝图尚有未交付项目。");
            long qty=r.IsDBNull(0)?0:r.GetInt64(0);
            int left=r.IsDBNull(1)?-1:r.GetInt32(1);
            if(qty==-2||left>=0)
            {
                if(left<runs) throw new InvalidOperationException("拷贝剩余流程不足或未知。");
            }
            else if(qty!=-1&&qty<=0) throw new InvalidOperationException("无法判断蓝图类型。");
        }
        cmd.Parameters.AddWithValue("$activity",reaction?"reaction":"manufacturing");
        cmd.CommandText="""
            SELECT m.material_type_id,coalesce(t.name,t.name_en,cast(m.material_type_id as text)),m.quantity,p.average_price
            FROM activity_materials m LEFT JOIN types t ON t.type_id=m.material_type_id
            LEFT JOIN prices p ON p.type_id=m.material_type_id
            WHERE m.blueprint_type_id=$id AND m.activity=$activity ORDER BY m.material_type_id
            """;
        using var reader=cmd.ExecuteReader();
        List<Material> rows=[];
        while(reader.Read())
        {
            long units=reader.GetInt64(2);
            decimal? price=reader.IsDBNull(3)?null:(decimal)reader.GetDouble(3);
            rows.Add(new(reader.GetInt32(0),reader.GetString(1),units,Quantity(units,runs,me,factor,reaction),price>0?price:null));
        }
        if(rows.Count==0) throw new ArgumentException("无对应材料配方，请检查蓝图类型 ID 和活动。");
        return rows;
    }
}

public partial class Shell
{
    void ShowMaterials(object sender,RoutedEventArgs e)
    {
        var file=path;
        if(file==null||file==Sync.Market)
        {
            var dialog=new OpenFileDialog{Title="选择含配方的旧版 industry.db",Filter="SQLite|*.db;*.sqlite;*.sqlite3"};
            if(dialog.ShowDialog(this)!=true)return;
            file=dialog.FileName;
        }
        MaterialWindow(this,file,null).ShowDialog();
    }

    internal Window MaterialWindow(Window owner,string file,Holding? instance)
    {
        var panel=new DockPanel{Margin=new Thickness(16)};
        var win=new Window{Owner=owner,Title="工业材料计算 · "+(instance?.Name??"配方模拟"),
            WindowStartupLocation=WindowStartupLocation.CenterOwner,Width=Math.Min(940,SystemParameters.WorkArea.Width),
            Height=Math.Min(600,SystemParameters.WorkArea.Height),Background=Background,Foreground=Foreground,FontFamily=FontFamily,FontSize=14,Content=panel};
        var inputs=new WrapPanel();
        DockPanel.SetDock(inputs,Dock.Top);
        panel.Children.Add(inputs);
        var result=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,10,0,10)};
        DockPanel.SetDock(result,Dock.Top);
        panel.Children.Add(result);
        var grid=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,Background=Table.Background,Foreground=Table.Foreground,
            RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,HeadersVisibility=DataGridHeadersVisibility.Column,
            ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader)),RowHeight=Table.RowHeight};
        foreach(var (label,key,width) in new[]{("材料","Name",250),("单流程基数","Base",130),("总需求","Needed",140),
            ("缓存均价","Reference",150),("参考金额 ISK","Value",180)})
            grid.Columns.Add(new DataGridTextColumn{Header=label,Width=width,Binding=new Binding(key){TargetNullValue="缺价",StringFormat=key is "Value" or "Reference"?"N2":null}});
        panel.Children.Add(grid);
        var copy=new Button{Content="复制多买",IsEnabled=false,Padding=new Thickness(8)};
        int revision=0;
        void Clear()
        {
            revision++;
            copy.IsEnabled=false;
            grid.ItemsSource=null;
            result.Text="按整批向上取整，每流程至少 1 件。反应不计 ME。均价仅供参考，不含安装费和税费。";
        }
        TextBox Field(string label,string value,bool locked=false)
        {
            inputs.Children.Add(new TextBlock{Text=label,VerticalAlignment=VerticalAlignment.Center});
            var field=new TextBox{Text=value,IsReadOnly=locked,Width=85,Padding=new Thickness(6),Margin=new Thickness(5)};
            field.TextChanged+=(_,_)=>Clear();
            inputs.Children.Add(field);
            return field;
        }
        var id=Field("蓝图类型 ID",instance?.Type.ToString()??(Table.SelectedItem as Item)?.Id.ToString()??"",instance!=null);
        var runs=Field("流程","1");
        var me=Field("ME",instance?.Me?.ToString()??"0",instance!=null);
        var factor=Field("设施倍率","1");
        var mode=new ComboBox{ItemsSource=new[]{"制造","反应"},SelectedIndex=0,Width=78,Margin=new Thickness(5)};
        mode.SelectionChanged+=(_,_)=>Clear();
        inputs.Children.Add(mode);
        var calculate=new Button{Content="计算",Padding=new Thickness(8),Margin=new Thickness(5)};
        inputs.Children.Add(calculate);
        inputs.Children.Add(copy);
        Clear();
        calculate.Click+=async (_,_)=>{
            Clear();
            int current=revision;
            if(!int.TryParse(id.Text,out int type)||type<=0||!int.TryParse(runs.Text,out int count)||count<1||
               !int.TryParse(me.Text,out int efficiency)||!decimal.TryParse(factor.Text,NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out var multiplier))
            {result.Text="请检查蓝图类型 ID、流程、ME 和倍率。";return;}
            bool reaction=mode.SelectedIndex==1;
            calculate.IsEnabled=false;
            try
            {
                var rows=await Task.Run(()=>Materials.Read(file,type,count,efficiency,multiplier,reaction,instance));
                if(current!=revision)return;
                grid.ItemsSource=rows;
                copy.IsEnabled=true;
                result.Text=Materials.Summary(rows);
            }
            catch(Exception ex){if(current==revision)result.Text=ex.Message;}
            finally{calculate.IsEnabled=true;}
        };
        copy.Click+=(_,_)=>{
            try{Clipboard.SetText(string.Join(Environment.NewLine,grid.Items.Cast<Material>().Select(m=>$"{m.Name} {m.Needed}")));}
            catch(System.Runtime.InteropServices.ExternalException){result.Text="剪贴板正忙，请稍后重试。";}
        };
        return win;
    }
}
