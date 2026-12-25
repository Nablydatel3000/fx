// First observed barrier times on a contiguous prefix. No trading orders.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <string>
#include <vector>
using I=int64_t;
template<class T>std::vector<T>read(const std::string&p,size_t n){std::vector<T>x(n);std::ifstream f(p,std::ios::binary);if(!f.read(reinterpret_cast<char*>(x.data()),n*sizeof(T)))throw std::runtime_error("read "+p);return x;}
struct Tree{
 size_t n;std::vector<I>v;bool maximum;
 Tree(const std::vector<I>&x,bool mx):n(1),maximum(mx){while(n<x.size())n*=2;v.assign(2*n,mx?std::numeric_limits<I>::min():std::numeric_limits<I>::max());std::copy(x.begin(),x.end(),v.begin()+n);for(size_t j=n-1;j;j--)v[j]=mx?std::max(v[2*j],v[2*j+1]):std::min(v[2*j],v[2*j+1]);}
 int first(size_t node,size_t left,size_t right,size_t a,size_t b,I threshold)const{
  if(right<=a||left>=b||(maximum?v[node]<threshold:v[node]>threshold))return -1;
  if(right-left==1)return int(left);
  size_t mid=(left+right)/2;int hit=first(2*node,left,mid,a,b,threshold);
  return hit>=0?hit:first(2*node+1,mid,right,a,b,threshold);
 }
};
int main(int argc,char**argv){try{
 if(argc!=5){throw std::runtime_error("prefix N M output");}
 std::string prefix=argv[1];size_t n=std::stoull(argv[2]),m=std::stoull(argv[3]);
 auto h=read<I>(prefix+"high.bin",n),l=read<I>(prefix+"low.bin",n);
 Tree high(h,true),low(l,false);h.clear();h.shrink_to_fit();l.clear();l.shrink_to_fit();
 auto entries=read<uint32_t>(prefix+"indices.bin",m),ends=read<uint32_t>(prefix+"ends.bin",m);
 auto baseline=read<I>(prefix+"entry.bin",m);auto atr=read<double>(prefix+"atr.bin",m);
 const I levels[]={20,30,40,50,75,100,150,200,300,400,500};
 std::ofstream out(argv[4],std::ios::binary);if(!out)throw std::runtime_error("output");
 for(size_t j=0;j<m;j++)for(size_t k=0;k<14;k++){
  I distance=k<11?levels[k]:(std::isfinite(atr[j])&&atr[j]>0?I(std::ceil((k==11?.5:k==12?1.:2.)*atr[j])):0);
  int up=-1,down=-1;
  if(distance>0){
   size_t a=entries[j],b=std::min<size_t>(ends[j],a+2880);
   up=high.first(1,0,high.n,a,b,baseline[j]+distance);
   down=low.first(1,0,low.n,a,b,baseline[j]-distance);
  }
  uint16_t row[2]={up<0?uint16_t(65535):uint16_t(up-int(entries[j])),down<0?uint16_t(65535):uint16_t(down-int(entries[j]))};
  out.write(reinterpret_cast<char*>(row),sizeof(row));
 }
 if(!out)throw std::runtime_error("write");
 }catch(const std::exception&e){std::cerr<<e.what()<<'\n';return 1;}}
