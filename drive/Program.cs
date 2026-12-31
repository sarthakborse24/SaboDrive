using Fsp;
using FI = Fsp.Interop.FileInfo;
using Fsp.Interop;
using System.Text.Json;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;

class Volume : FileSystemBase {
    readonly object gate = new();
    readonly byte[] acl;
    readonly string label;
    readonly ulong capacity;
    public Volume(string name, ulong size) {
        label=name; capacity=size;
        var sd=new RawSecurityDescriptor($"O:{WindowsIdentity.GetCurrent().User.Value}G:SYD:P(A;;FA;;;SY)(A;;FA;;;{WindowsIdentity.GetCurrent().User.Value})");
        acl=new byte[sd.BinaryLength];
        sd.GetBinaryForm(acl,0);
    }
    record Entry(string id,string name,bool dir,ulong size,ulong created,ulong modified,string data,Entry[] items,string error) {
        public FI Info => new FI { FileAttributes=dir?16u:32u, FileSize=size,AllocationSize=(size+4095)&~4095UL,
            CreationTime=created,LastWriteTime=modified,LastAccessTime=modified,ChangeTime=modified,
            IndexNumber=id=="root"?1:Convert.ToUInt64(id.Substring(0,15),16) };
    }
    class Failure(int code):Exception { public int Status=code; }
    Entry Call(string op,object id,string path=null,ulong offset=0,uint length=0,byte[] data=null,bool flag=false) {
        lock(gate) {
            Console.WriteLine(JsonSerializer.Serialize(new {op,id,path,offset,length,data,flag}));
            var line=Console.ReadLine();
            if(line==null)throw new IOException();
            var row=JsonSerializer.Deserialize<Entry>(line);
            if(row.error!=null)throw new Failure(row.error switch {
                "missing"=>STATUS_OBJECT_NAME_NOT_FOUND,"exists"=>STATUS_OBJECT_NAME_COLLISION,
                "nonempty"=>STATUS_DIRECTORY_NOT_EMPTY,"denied"=>STATUS_ACCESS_DENIED,
                "invalid"=>STATUS_OBJECT_NAME_INVALID,_=>STATUS_IO_DEVICE_ERROR});
            return row;
        }
    }
    public override int ExceptionHandler(Exception ex)=>ex is Failure f?f.Status:STATUS_IO_DEVICE_ERROR;
    public override int GetVolumeInfo(out VolumeInfo v){
        v=new VolumeInfo{TotalSize=capacity,FreeSize=capacity};v.SetVolumeLabel(label);return 0;
    }
    public override int GetSecurityByName(string path,out uint attrs,ref byte[] sd){
        attrs=Call("lookup",null,path).Info.FileAttributes;if(sd!=null)sd=acl;return 0;
    }
    public override int GetSecurity(object node,object desc,ref byte[] sd){sd=acl;return 0;}
    public override int Open(string path,uint options,uint access,out object node,out object desc,out FI info,out string normalized){
        var row=Call("open",null,path);node=row.id;desc=null;info=row.Info;normalized=null;return 0;
    }
    public override int Create(string path,uint options,uint access,uint attrs,byte[] sd,ulong alloc,out object node,out object desc,out FI info,out string normalized){
        var row=Call("create",null,path,flag:(options&1)!=0);node=row.id;desc=null;info=row.Info;normalized=null;return 0;
    }
    public override int GetFileInfo(object node,object desc,out FI info){info=Call("stat",node).Info;return 0;}
    public override bool ReadDirectoryEntry(object node,object desc,string pattern,string marker,ref object context,out string name,out FI info){
        if(context==null){
            var rows=Call("list",node).items.OrderBy(x=>x.name,StringComparer.OrdinalIgnoreCase);
            context=rows.Where(x=>marker==null||StringComparer.OrdinalIgnoreCase.Compare(x.name,marker)>0).GetEnumerator();
        }
        var it=(IEnumerator<Entry>)context;
        if(!it.MoveNext()){name=null;info=default;return false;}
        name=it.Current.name;info=it.Current.Info;return true;
    }
    public override int Read(object node,object desc,IntPtr buffer,ulong offset,uint len,out uint done){
        var bytes=Convert.FromBase64String(Call("read",node,null,offset,len).data);
        if(bytes.Length>len)throw new InvalidDataException();
        Marshal.Copy(bytes,0,buffer,bytes.Length);done=(uint)bytes.Length;return done==0&&len>0?STATUS_END_OF_FILE:0;
    }
    public override int Write(object node,object desc,IntPtr buffer,ulong offset,uint len,bool append,bool constrained,out uint done,out FI info){
        var bytes=new byte[len];Marshal.Copy(buffer,bytes,0,bytes.Length);
        var row=Call(append?"append":"write",node,null,offset,len,bytes,constrained);
        info=row.Info;done=uint.Parse(row.data);return 0;
    }
    public override int Overwrite(object node,object desc,uint attrs,bool replace,ulong allocation,out FI info){
        info=Call("overwrite",node).Info;return 0;
    }
    public override int SetFileSize(object node,object desc,ulong size,bool alloc,out FI info){
        info=Call("resize",node,null,size,flag:alloc).Info;return 0;
    }
    public override int SetBasicInfo(object node,object desc,uint attrs,ulong create,ulong access,ulong write,ulong change,out FI info){
        info=Call("time",node,null,write).Info;return 0;
    }
    public override int Flush(object node,object desc,out FI info){info=node==null?default:Call("flush",node).Info;return 0;}
    public override int CanDelete(object node,object desc,string path){Call("check",node);return 0;}
    public override void Cleanup(object node,object desc,string path,uint flags){if((flags&CleanupDelete)!=0)Call("delete",node);}
    public override void Close(object node,object desc){Call("close",node);}
    public override int Rename(object node,object desc,string path,string next,bool replace){Call("rename",node,next);return 0;}
    // Exercise the same callbacks and stdio transport as a mounted volume,
    // without loading the kernel driver or touching any user drive letter.
    static int Probe(){
        var volume=new Volume("Probe",1UL<<40);
        const string path=@"\Trip\測試.bin";
        volume.Create(@"\Trip",1,0,0,null,0,out var folder,out _,out _,out _);
        volume.Create(path,0,0,0,null,0,out var file,out _,out _,out _);
        var bytes=Enumerable.Range(0,65539).Select(x=>(byte)(x%251)).ToArray();
        var ptr=Marshal.AllocHGlobal(bytes.Length);
        try {
            Marshal.Copy(bytes,0,ptr,bytes.Length);
            volume.Write(file,null,ptr,0,(uint)bytes.Length,false,false,out var written,out var info);
            if(written!=bytes.Length||info.FileSize!=written)return 2;
            volume.Flush(file,null,out _);
            volume.Rename(file,null,path,@"\Trip\renamed.bin",false);
            volume.Close(file,null);
            volume.Open(@"\trip\RENAMED.bin",0,0,out var reopened,out _,out _,out _);
            volume.Read(reopened,null,ptr,234,16384,out var count);
            var read=new byte[count];
            Marshal.Copy(ptr,read,0,read.Length);
            if(!bytes.Skip(234).Take(16384).SequenceEqual(read))return 3;
            object context=null;
            if(!volume.ReadDirectoryEntry(folder,null,null,null,ref context,out var name,out _)||name!="renamed.bin")return 4;
            volume.Close(reopened,null);
            volume.Close(folder,null);
            return 0;
        } finally { Marshal.FreeHGlobal(ptr); }
    }
    static int Main(string[] args){
        Console.InputEncoding=Console.OutputEncoding=new System.Text.UTF8Encoding(false);
        if(args.Length==1 && args[0]=="--probe")return Probe();
        using var host=new FileSystemHost(new Volume(args[1],ulong.Parse(args[2]))) {
            SectorSize=512,SectorsPerAllocationUnit=8,MaxComponentLength=255,CasePreservedNames=true,
            UnicodeOnDisk=true,FileSystemName="SaboDrive",FileInfoTimeout=1000
        };
        if(host.Mount(args[0],null,true,0)<0)return 1;
        Console.Error.WriteLine("MOUNTED");
        using var parent=System.Diagnostics.Process.GetProcessById(int.Parse(args[3]));
        while(!parent.HasExited&&!File.Exists(args[4]))Thread.Sleep(250);
        host.Unmount();return 0;
    }
}
