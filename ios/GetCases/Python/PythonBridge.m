#import "PythonBridge.h"
#include <Python/Python.h>

static id<PythonHost> theHost;
static PyObject *theCall;       // ios_bridge.call

static NSString *text(PyObject *string) {
    Py_ssize_t size = 0;
    const char *bytes = string ? PyUnicode_AsUTF8AndSize(string, &size) : NULL;
    if (!bytes) { PyErr_Clear(); return @""; }
    return [[NSString alloc] initWithBytes:bytes length:size encoding:NSUTF8StringEncoding] ?: @"";
}

/// The error Python has raised, which is let go of.
static NSString *raised(void) {
    PyObject *error = PyErr_GetRaisedException();
    PyObject *said = error ? PyObject_Str(error) : NULL;
    NSString *what = [NSString stringWithFormat:@"%s: %@",
                      error ? Py_TYPE(error)->tp_name : "error", text(said)];
    Py_XDECREF(said);
    Py_XDECREF(error);
    return what;
}

// ---- The module `_getcases`: what Python calls the app by -----------------

static PyObject *hostTell(PyObject *self, PyObject *args) {
    Py_ssize_t token;
    PyObject *what, *json;
    if (!PyArg_ParseTuple(args, "nUU", &token, &what, &json)) return NULL;
    NSString *said = text(what), *with = text(json);
    Py_BEGIN_ALLOW_THREADS
    @autoreleasepool { [theHost tell:token what:said json:with]; }
    Py_END_ALLOW_THREADS
    Py_RETURN_NONE;
}

static PyObject *hostFetch(PyObject *self, PyObject *args) {
    PyObject *url;
    int solve;
    if (!PyArg_ParseTuple(args, "Up", &url, &solve)) return NULL;
    NSString *asked = text(url), *answer;
    Py_BEGIN_ALLOW_THREADS
    answer = [theHost fetch:asked solve:solve];
    Py_END_ALLOW_THREADS
    return PyUnicode_FromString(answer.UTF8String ?: "");
}

static PyMethodDef hostMethods[] = {
    {"tell", hostTell, METH_VARARGS, NULL},
    {"fetch", hostFetch, METH_VARARGS, NULL},
    {NULL, NULL, 0, NULL},
};
static struct PyModuleDef hostModule = {
    PyModuleDef_HEAD_INIT, "_getcases", NULL, -1, hostMethods,
};
static PyObject *makeHostModule(void) { return PyModule_Create(&hostModule); }

// ---------------------------------------------------------------------------

@implementation PythonBridge

+ (NSString *)startWithLibrary:(NSString *)library paths:(NSArray<NSString *> *)paths
                          home:(NSString *)home host:(id<PythonHost>)host {
    theHost = host;
    PyImport_AppendInittab("_getcases", makeHostModule);

    PyPreConfig before;
    PyPreConfig_InitIsolatedConfig(&before);
    before.utf8_mode = 1;
    PyStatus status = Py_PreInitialize(&before);
    if (PyStatus_Exception(status)) return @(status.err_msg ?: "Python could not be prepared");

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.write_bytecode = 0;              // the app's folder is read-only
    config.install_signal_handlers = 0;
    config.buffered_stdio = 0;
#if TARGET_OS_IPHONE
    config.use_system_logger = 1;
#endif
    status = PyConfig_SetBytesString(&config, &config.home, library.fileSystemRepresentation);
    if (!PyStatus_Exception(status)) status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) return @(status.err_msg ?: "Python could not be started");

    NSString *wrong = nil;
    PyObject *path = PySys_GetObject("path");      // borrowed
    for (NSString *each in paths.reverseObjectEnumerator) {
        PyObject *folder = PyUnicode_FromString(each.UTF8String);
        PyList_Insert(path, 0, folder);
        Py_XDECREF(folder);
    }
    PyObject *module = PyImport_ImportModule("ios_bridge");
    PyObject *made = module ? PyObject_CallMethod(module, "start", "s", home.UTF8String) : NULL;
    if (made) theCall = PyObject_GetAttrString(module, "call");
    if (!theCall) wrong = raised();
    Py_XDECREF(made);
    Py_XDECREF(module);
    // Let go of Python: each call takes it for as long as it needs.
    PyEval_SaveThread();
    return wrong;
}

+ (NSString *)call:(NSString *)name arguments:(NSString *)arguments token:(NSInteger)token {
    PyGILState_STATE state = PyGILState_Ensure();
    PyObject *answer = PyObject_CallFunction(theCall, "ssn", name.UTF8String,
                                             arguments.UTF8String, (Py_ssize_t)token);
    NSString *said;
    if (answer) {
        said = text(answer);
    } else {
        NSData *json = [NSJSONSerialization dataWithJSONObject:@{@"error": raised()} options:0 error:nil];
        said = [[NSString alloc] initWithData:json encoding:NSUTF8StringEncoding];
    }
    Py_XDECREF(answer);
    PyGILState_Release(state);
    return said;
}

@end
