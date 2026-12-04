# Makefile for HISD sample (hisd2netcdf)
# 依赖 netcdf-c 开发库：
#   Ubuntu/Debian: apt-get install libnetcdf-dev
#   CentOS/RHEL:   yum install netcdf-devel
#   conda:         conda install -c conda-forge libnetcdf
# 默认通过 nc-config 获取头文件与库路径；也可手动指定：
#   make NC_CFLAGS="-I/path/include" NC_LIBS="-L/path/lib -lnetcdf"
CC ?= gcc
NC_CFLAGS ?= $(shell nc-config --cflags 2>/dev/null)
NC_LIBS   ?= $(shell nc-config --libs 2>/dev/null || echo -lnetcdf)
CFLAGS ?= -O2
LIB = $(NC_LIBS) -lm

MODULE = hisd2netcdf

SRC = main.c hisd_pixlin2lonlat.c hisd_read.c date_utl.c
OBJ = $(SRC:%.c=%.o)

$(MODULE) : $(OBJ)
	$(CC) -o $@ $(OBJ) $(LIB)

.c.o:
	$(CC) $(CFLAGS) -c -Wall $(NC_CFLAGS) $<

clean:
	-rm -f *.o $(MODULE)

main.o               : hisd.h hisd2netcdf.h date_utl.h
hisd_pixlin2lonlat.o : hisd.h
hisd_read.o          : hisd.h
date_utl.o           : date_utl.h
